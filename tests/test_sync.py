import csv
import io
import json
import os
import sqlite3
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, urlparse

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import claimfeed_sync as cs  # noqa: E402


def make_claims(n, year=2026):
    return [
        {
            "id": f"C-{i:04d}",
            "service_date": f"{year}-01-{(i % 28) + 1:02d}",
            "patient": "Pat Example",
            "provider": "Clinic",
            "insurer": "Test Plan",
            "status": "Processed",
            "billed": 100.0 + i,
            "allowed": None,
            "plan_paid": 50.5,
            "patient_responsibility": 10.0,
            "sample": True,
            "line_items": [{"procedure_code": "99213", "billed": 100.0 + i}],
        }
        for i in range(n)
    ]


class State:
    claims = []
    mode = None  # "401", "429", "5xx", "big"
    seen_auth = []
    calls = 0


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, status, body, headers=None):
        data = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        State.calls += 1
        State.seen_auth.append(self.headers.get("Authorization"))
        url = urlparse(self.path)
        if State.mode == "redirect":
            self.send_response(302)
            self.send_header("Location", State.redirect_to)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        q = {k: v[0] for k, v in parse_qs(url.query).items()}
        if State.mode == "401":
            return self._send(401, {"error": {"code": "invalid_api_key", "message": "no"}})
        if State.mode == "429":
            return self._send(429, {"error": {"code": "rate_limited", "message": "slow"}}, {"Retry-After": "3600"})
        if State.mode == "429short":
            State.mode = None
            return self._send(429, {"error": {"code": "rate_limited", "message": "slow"}}, {"Retry-After": "0"})
        if State.mode == "5xx":
            return self._send(503, {"error": {"code": "server_error", "message": "oops"}})
        if url.path != "/api/v1/claims":
            return self._send(404, {"error": {"code": "not_found", "message": "none"}})
        claims = State.claims
        if "from_date" not in q and State.mode == "big":
            return self._send(400, {"error": {"code": "invalid_request", "message": "2,000 or more claims match. Read one year at a time with from_date and to_date."}})
        if "from_date" in q:
            claims = [c for c in claims if c["service_date"] and q["from_date"] <= c["service_date"] <= q["to_date"]]
        size, page = int(q.get("page_size", 50)), int(q.get("page", 1))
        chunk = claims[(page - 1) * size : page * size]
        total = len(claims)
        self._send(200, {
            "claims": chunk, "page": page, "page_size": size, "total": total,
            "pages": max(1, -(-total // size)), "has_next": page * size < total,
            "withheld": {"count": 0, "reasons": []},
            "withheld_on_page": {"count": 0, "reasons": []},
        })


class FakeServerCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = HTTPServer(("127.0.0.1", 0), Handler)
        cls.base = f"http://127.0.0.1:{cls.server.server_port}/api/v1"
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def setUp(self):
        State.claims = make_claims(5)
        State.mode = None
        State.seen_auth = []
        State.calls = 0
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def run_cli(self, *argv, env=None):
        out, err = io.StringIO(), io.StringIO()
        code = cs.run(list(argv), environ=env or {}, stdout=out, stderr=err, sleep=lambda s: None)
        return code, out.getvalue(), err.getvalue()


class TestCommands(FakeServerCase):
    def test_paging_reads_every_page(self):
        State.claims = make_claims(450)
        code, out, _ = self.run_cli("json", "--base-url", self.base, "--key", "cfk_x")
        self.assertEqual(code, 0)
        self.assertEqual(len(out.splitlines()), 450)
        self.assertEqual(State.calls, 3)

    def test_csv(self):
        path = os.path.join(self.tmp.name, "c.csv")
        code, _, _ = self.run_cli("csv", path, "--base-url", self.base, "--key", "k")
        self.assertEqual(code, 0)
        with open(path, newline="") as handle:
            rows = list(csv.DictReader(handle))
        self.assertEqual(len(rows), 5)
        self.assertEqual(list(rows[0]), cs.COLUMNS)
        self.assertEqual(rows[0]["allowed"], "")
        self.assertEqual(rows[0]["billed"], "100.0")
        self.assertEqual(json.loads(rows[0]["line_items"])[0]["procedure_code"], "99213")

    def test_sqlite_upsert_is_idempotent(self):
        path = os.path.join(self.tmp.name, "c.db")
        args = ("sqlite", path, "--base-url", self.base, "--key", "k")
        _, _, err = self.run_cli(*args)
        self.assertIn("5 added, 0 updated, 0 unchanged", err)
        _, _, err = self.run_cli(*args)
        self.assertIn("0 added, 0 updated, 5 unchanged", err)
        State.claims[0]["status"] = "Rejected"
        State.claims.append(make_claims(6)[5])
        _, _, err = self.run_cli(*args)
        self.assertIn("1 added, 1 updated, 4 unchanged", err)
        db = sqlite3.connect(path)
        self.addCleanup(db.close)
        self.assertEqual(db.execute("select count(*) from claims").fetchone()[0], 6)
        self.assertEqual(db.execute("select status from claims where id='C-0000'").fetchone()[0], "Rejected")

    def test_prune(self):
        path = os.path.join(self.tmp.name, "c.db")
        args = ("sqlite", path, "--base-url", self.base, "--key", "k")
        self.run_cli(*args)
        State.claims = State.claims[:3]
        self.run_cli(*args)
        db = sqlite3.connect(path)
        self.addCleanup(db.close)
        self.assertEqual(db.execute("select count(*) from claims").fetchone()[0], 5)
        _, _, err = self.run_cli(*args, "--prune")
        self.assertIn("2 removed", err)

    def test_year_by_year_fallback(self):
        State.mode = "big"
        State.claims = make_claims(3, 2026) + [dict(c, id="D" + c["id"]) for c in make_claims(2, 2025)]
        code, out, _ = self.run_cli("json", "--base-url", self.base, "--key", "k")
        self.assertEqual(code, 0)
        self.assertEqual(len(out.splitlines()), 5)

    def test_prune_by_year_keeps_claims_it_did_not_read(self):
        path = os.path.join(self.tmp.name, "c.db")
        args = ("sqlite", path, "--base-url", self.base, "--key", "k")
        old = dict(make_claims(1, 2001)[0], id="OLD")
        undated = dict(make_claims(1)[0], id="UNDATED", service_date=None)
        State.claims = make_claims(3) + [old, undated]
        self.run_cli(*args)
        State.claims = State.claims[1:]  # one 2026 claim disappears
        State.mode = "big"
        _, _, err = self.run_cli(*args, "--prune")
        self.assertIn("1 removed", err)

    def test_sqlite_refuses_another_layout(self):
        path = os.path.join(self.tmp.name, "guide.db")
        db = sqlite3.connect(path)
        db.execute("CREATE TABLE claims (id TEXT PRIMARY KEY, service_date TEXT, data TEXT)")
        db.commit()
        db.close()
        other = os.path.join(self.tmp.name, "other.db")
        db = sqlite3.connect(other)
        db.execute("CREATE TABLE notes (body TEXT)")
        db.commit()
        db.close()
        text = os.path.join(self.tmp.name, "notes.txt")
        with open(text, "w") as handle:
            handle.write("not a database, just some text\n" * 10)
        for target in (path, other, text):
            with self.subTest(target=target):
                with open(target, "rb") as handle:
                    before = handle.read()
                code, _, err = self.run_cli("sqlite", target, "--prune", "--base-url", self.base, "--key", "k")
                self.assertEqual(code, 1)
                self.assertIn(target, err)
                self.assertIn("Choose another path", err)
                self.assertEqual(len(err.strip().splitlines()), 1)
                with open(target, "rb") as handle:
                    self.assertEqual(handle.read(), before)


class TestKeyAndErrors(FakeServerCase):
    def test_sample_key_notice_and_no_key_printed(self):
        code, _, err = self.run_cli("json", "--base-url", self.base)
        self.assertEqual(code, 0)
        self.assertIn("sample key", err)
        self.assertEqual(State.seen_auth[0], "Bearer " + cs.SAMPLE_KEY)

    def test_env_key_second_name(self):
        self.run_cli("json", "--base-url", self.base, env={"CLAIMFEED_API_KEY": "cfk_other"})
        self.assertEqual(State.seen_auth[0], "Bearer cfk_other")

    def test_env_key(self):
        _, _, err = self.run_cli("json", "--base-url", self.base, env={"CLAIMFEED_KEY": "cfk_secret123", "CLAIMFEED_API_KEY": "cfk_other"})
        self.assertEqual(State.seen_auth[0], "Bearer cfk_secret123")
        self.assertNotIn("sample key", err)
        self.assertNotIn("cfk_secret123", err)

    def test_malformed_key_is_not_printed(self):
        code, _, err = self.run_cli("json", "--base-url", self.base, "--key", "cfk_secret123\r\nx")
        self.assertEqual(code, 1)
        self.assertNotIn("cfk_secret123", err)

    def test_redirect_is_not_followed(self):
        other = HTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=other.serve_forever, daemon=True).start()
        self.addCleanup(other.server_close)
        self.addCleanup(other.shutdown)
        State.mode = "redirect"
        State.redirect_to = f"http://localhost:{other.server_port}/api/v1/claims"
        code, _, err = self.run_cli("json", "--base-url", self.base, "--key", "cfk_secret123")
        self.assertEqual(code, 1)
        self.assertIn("redirect (302)", err)
        self.assertEqual(len(err.strip().splitlines()), 1)
        self.assertNotIn("cfk_secret123", err)
        self.assertEqual(State.calls, 1)

    def test_base_url_must_be_https_or_local(self):
        for url in (
            "http://example.com/api/v1",
            "http://localhost.example.com/api/v1",
            "http://localhost@example.com/api/v1",
            "ftp://localhost/api/v1",
            "example.com/api/v1",
        ):
            with self.subTest(url=url):
                code, _, err = self.run_cli("json", "--base-url", url, "--key", "cfk_secret123")
                self.assertEqual(code, 1)
                self.assertIn("--base-url", err)
                self.assertNotIn("cfk_secret123", err)
        for url in ("https://example.com", "http://localhost:1", "http://127.0.0.1:1"):
            cs.Client(url, "k")

    def test_401(self):
        State.mode = "401"
        code, _, err = self.run_cli("json", "--base-url", self.base, "--key", "cfk_secret123")
        self.assertEqual(code, 1)
        self.assertIn("401", err)
        self.assertNotIn("cfk_secret123", err)
        self.assertEqual(len(err.strip().splitlines()), 1)

    def test_429_long_wait_gives_message(self):
        State.mode = "429"
        code, _, err = self.run_cli("json", "--base-url", self.base, "--key", "k")
        self.assertEqual(code, 1)
        self.assertIn("3600 seconds", err)

    def test_429_short_wait_retries(self):
        State.mode = "429short"
        code, out, _ = self.run_cli("json", "--base-url", self.base, "--key", "k")
        self.assertEqual(code, 0)
        self.assertEqual(len(out.splitlines()), 5)

    def test_5xx(self):
        State.mode = "5xx"
        code, _, err = self.run_cli("json", "--base-url", self.base, "--key", "k")
        self.assertEqual(code, 1)
        self.assertIn("503", err)
        self.assertEqual(State.calls, 3)

    def test_unreachable(self):
        code, _, err = self.run_cli("json", "--base-url", "http://127.0.0.1:9/api/v1", "--key", "k")
        self.assertEqual(code, 1)
        self.assertIn("Could not reach", err)


@unittest.skipUnless(os.environ.get("CLAIMFEED_LIVE") == "1", "set CLAIMFEED_LIVE=1 to run")
class TestLive(unittest.TestCase):
    def test_sample_key_reads_claims(self):
        client = cs.Client(cs.DEFAULT_BASE_URL, cs.SAMPLE_KEY)
        claims = cs.read_all(client)
        self.assertEqual(len(claims), 59)
        self.assertTrue(all(c["sample"] for c in claims))


if __name__ == "__main__":
    unittest.main()
