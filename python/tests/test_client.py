"""Runs against a small fake server on this machine. CLAIMFEED_LIVE=1 also reads the public sample."""

import contextlib
import io
import json
import os
import threading
import unittest
from datetime import date
from http.server import BaseHTTPRequestHandler, HTTPServer
from unittest import mock
from urllib.parse import parse_qs, urlsplit

import claimfeed
from claimfeed import ClaimFeed, ClaimFeedError, TooManyClaimsError
from claimfeed.__main__ import main


def row(n):
    return {"id": f"C-{n}", "service_date": "2026-01-02", "patient": "Pat Example", "provider": None,
            "insurer": "Plan", "status": "Processed", "billed": 100.0, "allowed": None,
            "plan_paid": 50.0, "patient_responsibility": 0.0, "sample": True, "line_items": []}


class Handler(BaseHTTPRequestHandler):
    answers: list = []
    seen: list = []

    def log_message(self, *args):
        pass

    def do_GET(self):
        url = urlsplit(self.path)
        self.seen.append((url.path, parse_qs(url.query), dict(self.headers)))
        status, body, headers = self.answers.pop(0)
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(status)
        for name, value in headers.items():
            self.send_header(name, value)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


def error(status, code, message, **headers):
    return status, {"error": {"code": code, "message": message}}, headers


class ClientTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = HTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.url = f"http://127.0.0.1:{cls.server.server_port}/api/v1"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def setUp(self):
        Handler.answers, Handler.seen = [], []
        self.client = ClaimFeed("cfk_test", base_url=self.url)
        patch = mock.patch("claimfeed._client.time.sleep")
        self.sleep = patch.start()
        self.addCleanup(patch.stop)

    def test_claims_follow_pages_and_drop_repeats(self):
        Handler.answers = [(200, {"claims": [row(1), row(2)], "has_next": True}, {}),
                           (200, {"claims": [row(2), row(3)], "has_next": False}, {})]
        got = list(self.client.claims(from_date=date(2026, 1, 1), to_date="2026-12-31"))
        self.assertEqual([c["id"] for c in got], ["C-1", "C-2", "C-3"])
        path, query, headers = Handler.seen[1]
        self.assertEqual(path, "/api/v1/claims")
        self.assertEqual(query, {"from_date": ["2026-01-01"], "to_date": ["2026-12-31"],
                                 "include": ["lines"], "page_size": ["200"], "page": ["2"]})
        self.assertEqual(headers["Authorization"], "Bearer cfk_test")

    def test_unreadable_claims_are_an_error_not_a_short_list(self):
        Handler.answers = [(200, {"claims": [], "has_next": False, "withheld_on_page": {"count": 1}}, {})]
        with self.assertRaises(ClaimFeedError):
            list(self.client.claims())

    def test_claim_id_stays_one_path_segment(self):
        Handler.answers = [(200, {"claim": row(1)}, {})]
        self.client.claim("a/../b?x")
        self.assertEqual(Handler.seen[0][0], "/api/v1/claims/a%2F..%2Fb%3Fx")
        for bad in ("", ".", ".."):
            with self.assertRaises(ValueError):
                self.client.claim(bad)

    def test_errors_carry_status_and_code(self):
        Handler.answers = [error(402, "plan_required", "No current plan.")]
        with self.assertRaises(ClaimFeedError) as caught:
            self.client.me()
        self.assertEqual((caught.exception.status, caught.exception.code), (402, "plan_required"))
        self.assertEqual(str(caught.exception), "No current plan.")

    def test_too_many_claims(self):
        Handler.answers = [error(400, "invalid_request", "2,000 or more claims match. Read one year.")]
        with self.assertRaises(TooManyClaimsError):
            list(self.client.claims())

    def test_short_rate_limit_is_waited_out_once(self):
        Handler.answers = [error(429, "rate_limited", "slow", **{"Retry-After": "7"}), (200, {"plan": "x"}, {})]
        self.assertEqual(self.client.me(), {"plan": "x"})
        self.sleep.assert_called_once_with(7)

    def test_long_rate_limit_is_raised(self):
        Handler.answers = [error(429, "rate_limited", "slow", **{"Retry-After": "3600"})]
        with self.assertRaises(ClaimFeedError) as caught:
            self.client.me()
        self.assertEqual(caught.exception.retry_after, 3600)
        self.sleep.assert_not_called()

    def test_server_error_is_tried_three_times(self):
        Handler.answers = [(503, b"busy", {})] * 3
        with self.assertRaises(ClaimFeedError):
            self.client.me()
        self.assertEqual(len(Handler.seen), 3)

    def test_redirect_never_takes_the_key_along(self):
        Handler.answers = [(302, b"", {"Location": self.url + "/elsewhere"})]
        with self.assertRaises(ClaimFeedError):
            self.client.me()
        self.assertEqual(len(Handler.seen), 1)

    def test_answer_that_is_not_json(self):
        Handler.answers = [(200, b"<html>", {})]
        with self.assertRaises(ClaimFeedError):
            self.client.me()

    def test_key_rules(self):
        with mock.patch.dict(os.environ, clear=True):
            with self.assertRaises(ValueError):
                ClaimFeed()
        with mock.patch.dict(os.environ, {"CLAIMFEED_KEY": " cfk_env\n"}):
            self.assertEqual(ClaimFeed()._key, "cfk_env")
        with self.assertRaises(ValueError) as caught:
            ClaimFeed("cfk_se cret")
        self.assertNotIn("cret", str(caught.exception))
        self.assertNotIn("cfk_test", repr(self.client))

    def test_base_url_rules(self):
        for bad in ("http://example.com", "ftp://x", "https://user@example.com", "nonsense"):
            with self.assertRaises(ValueError):
                ClaimFeed("k", base_url=bad)

    def test_unreachable(self):
        with self.assertRaises(ClaimFeedError) as caught:
            ClaimFeed("k", base_url="http://127.0.0.1:1").me()
        self.assertIsNone(caught.exception.status)

    def test_command_formats(self):
        for form, wanted in (("csv", "C-1,2026-01-02,Pat Example,,Plan"), ("json", '"id": "C-1"'),
                             ("table", "2026-01-02  Pat Example")):
            Handler.answers = [(200, {"claims": [row(1)], "has_next": False}, {})]
            out = io.StringIO()
            with mock.patch("claimfeed.__main__.ClaimFeed", return_value=self.client), \
                    contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(main(["claims", "--format", form]), 0)
            self.assertIn(wanted, out.getvalue())


@unittest.skipUnless(os.environ.get("CLAIMFEED_LIVE"), "set CLAIMFEED_LIVE=1 to read the public sample")
class LiveSampleTest(unittest.TestCase):
    def test_every_call(self):
        cf = ClaimFeed.sample()
        claims = list(cf.claims())
        self.assertTrue(claims and all(c["sample"] for c in claims))
        self.assertEqual(cf.claim(claims[0]["id"])["id"], claims[0]["id"])
        self.assertEqual(cf.spending()["totals"]["claims"], len(claims))
        self.assertEqual(len(cf.connections()), cf.me()["connections"])
        with self.assertRaises(ClaimFeedError) as caught:
            cf.claim("NOPE")
        self.assertEqual(caught.exception.code, "not_found")


if __name__ == "__main__":
    unittest.main()
