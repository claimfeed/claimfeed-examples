#!/usr/bin/env python3
"""claimfeed-sync: copy your ClaimFeed claims to a CSV file, a SQLite database or JSON lines.

Standard library only, Python 3.10 or newer. See README.md.
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import sqlite3
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import date

__version__ = "0.1.0"

DEFAULT_BASE_URL = "https://claimfeed.app/api/v1"
SAMPLE_KEY = "cfk_SAMPLE-invented-claims-only-not-a-real-key"
PAGE_SIZE = 200
MAX_RETRY_WAIT = 30  # seconds we are willing to wait on Retry-After
EARLIEST_YEAR = 2000

COLUMNS = [
    "id",
    "service_date",
    "patient",
    "provider",
    "insurer",
    "status",
    "billed",
    "allowed",
    "plan_paid",
    "patient_responsibility",
    "sample",
    "line_items",
]

SQLITE_COLUMNS = COLUMNS + ["data", "first_seen", "last_changed"]


class SyncError(Exception):
    """An error with a one-line message fit to show to a person."""


class TooManyClaims(SyncError):
    """The server refused a range because 2,000 or more claims matched."""


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Leave a redirect as an error, so the key is never sent on to another address."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _opener(base_url: str) -> urllib.request.OpenerDirector:
    """Check the address before any key is sent to it, and build the opener for it."""
    try:
        parts = urllib.parse.urlsplit(base_url)
        host = parts.hostname
        parts.port  # raises ValueError if the port is not a number
    except ValueError:
        host = None
    if not host or "@" in parts.netloc:
        raise SyncError("The --base-url is not a usable address.")
    if parts.scheme == "https":
        return urllib.request.build_opener(_NoRedirect)
    if parts.scheme == "http" and host in ("localhost", "127.0.0.1"):
        # No proxy: plain http must not leave this machine.
        return urllib.request.build_opener(_NoRedirect, urllib.request.ProxyHandler({}))
    raise SyncError("The --base-url must start with https:// (http:// is allowed only for localhost).")


class Client:
    def __init__(self, base_url: str, key: str, sleep=time.sleep):
        self.base_url = base_url.rstrip("/")
        self._open = _opener(self.base_url).open
        self._key = key
        self._sleep = sleep
        self.requests = 0
        # (first day, last day) read by read_all when it went year by year, else None
        self.window: tuple[str, str] | None = None

    def get(self, path: str, params: dict | None = None) -> dict:
        url = self.base_url + path
        if params:
            url += "?" + urllib.parse.urlencode(params)
        attempts = 0
        while True:
            attempts += 1
            request = urllib.request.Request(
                url,
                headers={
                    "Authorization": "Bearer " + self._key,
                    "Accept": "application/json",
                    "User-Agent": "claimfeed-sync/" + __version__,
                },
            )
            self.requests += 1
            try:
                with self._open(request, timeout=60) as answer:
                    return json.load(answer)
            except urllib.error.HTTPError as error:
                code, message = _error_details(error)
                error.close()
                status = error.code
                if 300 <= status < 400:
                    raise SyncError(
                        f"The server answered with a redirect ({status}). It was not followed."
                    )
                if status == 429:
                    wait = _retry_after(error)
                    if attempts == 1 and wait is not None and wait <= MAX_RETRY_WAIT:
                        self._sleep(wait)
                        continue
                    when = f"{wait} seconds" if wait is not None else "a while"
                    raise SyncError(
                        f"Rate limited (429): ClaimFeed asks you to wait {when}. Try again later."
                    )
                if status >= 500:
                    if attempts < 3:
                        self._sleep(2 * attempts)
                        continue
                    raise SyncError(
                        f"ClaimFeed had a server problem ({status}). Try again later."
                    )
                if status == 401:
                    raise SyncError(
                        "ClaimFeed refused the API key (401): it is missing, wrong, revoked or expired."
                    )
                if code == "invalid_request" and "2,000 or more" in message:
                    raise TooManyClaims(message)
                raise SyncError(f"ClaimFeed answered {status} {code or ''}: {message}".replace("  ", " "))
            except urllib.error.URLError as error:
                raise SyncError(f"Could not reach {self.base_url}: {error.reason}")
            except (TimeoutError, OSError) as error:
                raise SyncError(f"Could not reach {self.base_url}: {error}")
            except json.JSONDecodeError:
                raise SyncError(f"{self.base_url} did not answer with JSON.")
            except ValueError:
                # http.client puts the whole header, key included, in this error's text.
                raise SyncError(
                    "The request could not be built. Check the API key and --base-url for stray characters."
                )


def _error_details(error: urllib.error.HTTPError) -> tuple[str, str]:
    try:
        body = json.load(error)["error"]
        return str(body.get("code", "")), str(body.get("message", ""))
    except Exception:
        return "", error.reason if isinstance(error.reason, str) else ""


def _retry_after(error: urllib.error.HTTPError) -> int | None:
    value = error.headers.get("Retry-After") if error.headers else None
    try:
        return max(0, int(value))
    except (TypeError, ValueError):
        return None


def read_window(client: Client, start: str | None = None, end: str | None = None) -> list[dict]:
    """Read every claim in a service-date range (or all claims), with line items."""
    claims: list[dict] = []
    page = 1
    while True:
        params = {"include": "lines", "page_size": PAGE_SIZE, "page": page}
        if start:
            params["from_date"] = start
        if end:
            params["to_date"] = end
        answer = client.get("/claims", params)
        if (answer.get("withheld_on_page") or {}).get("count"):
            raise SyncError("Some claims could not be read just now. Try again later.")
        claims.extend(answer["claims"])
        if not answer.get("has_next"):
            return claims
        page += 1


def read_all(client: Client, from_year: int | None = None, today: date | None = None) -> list[dict]:
    """Read every claim. Falls back to one year at a time for very large accounts.

    Reading by year skips claims with no service date, and sets client.window to
    the range of days that was read.
    """
    client.window = None
    if from_year is None:
        try:
            return read_window(client)
        except TooManyClaims:
            pass
    this_year = (today or date.today()).year
    claims: dict[str, dict] = {}
    empty_run = 0
    year = this_year
    stop = from_year if from_year is not None else EARLIEST_YEAR
    while year >= stop:
        rows = read_window(client, f"{year}-01-01", f"{year}-12-31")
        for row in rows:
            claims[row["id"]] = row
        empty_run = 0 if rows else empty_run + 1
        if from_year is None and empty_run >= 3:
            break
        year -= 1
    oldest = max(year, stop)  # the last year actually requested
    client.window = (f"{oldest}-01-01", f"{this_year}-12-31")
    return list(claims.values())


def _cell(claim: dict, column: str):
    value = claim.get(column)
    if column == "line_items":
        return json.dumps(value or [], separators=(",", ":"), sort_keys=True)
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    return value


def write_csv(claims: list[dict], path: str) -> None:
    with open(path, "w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(COLUMNS)
        for claim in claims:
            writer.writerow([_cell(claim, column) for column in COLUMNS])


def _check_layout(db: sqlite3.Connection, path: str) -> None:
    """Refuse a database that something else laid out, before writing to it."""
    tables = {
        row[0]
        for row in db.execute(
            "SELECT name FROM sqlite_master WHERE type IN ('table', 'view') "
            "AND name NOT LIKE 'sqlite_%'"
        )
    }
    columns = [row[1] for row in db.execute("PRAGMA table_info(claims)")]
    if tables and columns != SQLITE_COLUMNS:
        raise SyncError(
            f"{path} holds a database with a different table layout. Choose another path."
        )


def sync_sqlite(
    claims: list[dict],
    path: str,
    prune: bool = False,
    window: tuple[str, str] | None = None,
) -> dict:
    """Upsert claims by id. Returns counts of added, updated, unchanged and removed.

    With prune, stored claims missing from `claims` are deleted. If only a range of
    days was read, pass it as `window`: claims outside it, or undated, are kept.
    """
    db = sqlite3.connect(path)
    counts = {"added": 0, "updated": 0, "unchanged": 0, "removed": 0}
    try:
        try:
            _check_layout(db, path)
        except sqlite3.DatabaseError as error:
            raise SyncError(f"Could not read {path} as a database ({error}). Choose another path.")
        with db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS claims ("
                "id TEXT PRIMARY KEY, service_date TEXT, patient TEXT, provider TEXT, "
                "insurer TEXT, status TEXT, billed REAL, allowed REAL, plan_paid REAL, "
                "patient_responsibility REAL, sample INTEGER, line_items TEXT, "
                "data TEXT NOT NULL, first_seen TEXT NOT NULL, last_changed TEXT NOT NULL)"
            )
            now = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
            existing = dict(db.execute("SELECT id, data FROM claims"))
            for claim in claims:
                data = json.dumps(claim, sort_keys=True, separators=(",", ":"))
                if claim["id"] not in existing:
                    counts["added"] += 1
                elif existing[claim["id"]] == data:
                    counts["unchanged"] += 1
                    continue
                else:
                    counts["updated"] += 1
                values = [
                    claim.get(c) for c in COLUMNS if c not in ("line_items", "sample")
                ]
                db.execute(
                    "INSERT INTO claims (id, service_date, patient, provider, insurer, status, "
                    "billed, allowed, plan_paid, patient_responsibility, sample, line_items, "
                    "data, first_seen, last_changed) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) "
                    "ON CONFLICT(id) DO UPDATE SET service_date=excluded.service_date, "
                    "patient=excluded.patient, provider=excluded.provider, insurer=excluded.insurer, "
                    "status=excluded.status, billed=excluded.billed, allowed=excluded.allowed, "
                    "plan_paid=excluded.plan_paid, "
                    "patient_responsibility=excluded.patient_responsibility, "
                    "sample=excluded.sample, line_items=excluded.line_items, "
                    "data=excluded.data, last_changed=excluded.last_changed",
                    values
                    + [
                        1 if claim.get("sample") else 0,
                        json.dumps(claim.get("line_items") or [], sort_keys=True),
                        data,
                        now,
                        now,
                    ],
                )
            if prune:
                keep = {c["id"] for c in claims}
                if window:
                    in_scope = {
                        row[0]
                        for row in db.execute(
                            "SELECT id FROM claims WHERE service_date BETWEEN ? AND ?", window
                        )
                    }
                else:
                    in_scope = set(existing)
                for old in in_scope - keep:
                    db.execute("DELETE FROM claims WHERE id = ?", (old,))
                    counts["removed"] += 1
    finally:
        db.close()
    return counts


def write_json_lines(claims: list[dict], stream) -> None:
    for claim in claims:
        stream.write(json.dumps(claim, sort_keys=True) + "\n")


def build_parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--key", help="ClaimFeed API key (default: CLAIMFEED_KEY or CLAIMFEED_API_KEY, else the published sample key)")
    common.add_argument("--base-url", default=DEFAULT_BASE_URL, help="API address (default: %(default)s)")
    common.add_argument("--from-year", type=int, help="read year by year, back to this year (for accounts with 2,000 or more claims)")
    parser = argparse.ArgumentParser(
        prog="claimfeed-sync",
        description="Copy your ClaimFeed claims to a CSV file, a SQLite database or JSON lines.",
    )
    parser.add_argument("--version", action="version", version="claimfeed-sync " + __version__)
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("csv", parents=[common], help="write every claim to a CSV file")
    p.add_argument("path")
    p = sub.add_parser("sqlite", parents=[common], help="keep a SQLite database up to date (safe to repeat)")
    p.add_argument("path")
    p.add_argument("--prune", action="store_true", help="also delete stored claims that no longer appear")
    sub.add_parser("json", parents=[common], help="print claims as JSON lines")
    return parser


def run(argv: list[str], environ=None, stdout=None, stderr=None, sleep=time.sleep) -> int:
    environ = os.environ if environ is None else environ
    stdout = sys.stdout if stdout is None else stdout
    stderr = sys.stderr if stderr is None else stderr
    args = build_parser().parse_args(argv)
    key = args.key or environ.get("CLAIMFEED_KEY") or environ.get("CLAIMFEED_API_KEY")
    key = key.strip() if key else key
    if not key:
        key = SAMPLE_KEY
        print(
            "claimfeed-sync: no API key given, using the published sample key (invented claims). "
            "Set CLAIMFEED_KEY or use --key to read your own.",
            file=stderr,
        )
    try:
        client = Client(args.base_url, key, sleep=sleep)
        claims = read_all(client, args.from_year)
        if args.command == "csv":
            write_csv(claims, args.path)
            print(f"Wrote {len(claims)} claims to {args.path}", file=stderr)
        elif args.command == "sqlite":
            c = sync_sqlite(claims, args.path, args.prune, client.window)
            print(
                f"{len(claims)} claims read: {c['added']} added, {c['updated']} updated, "
                f"{c['unchanged']} unchanged, {c['removed']} removed ({args.path})",
                file=stderr,
            )
        else:
            write_json_lines(claims, stdout)
    except SyncError as error:
        print(f"claimfeed-sync: {error}", file=stderr)
        return 1
    except (OSError, sqlite3.Error) as error:
        print(f"claimfeed-sync: could not write the output: {error}", file=stderr)
        return 1
    return 0


def main() -> None:
    sys.exit(run(sys.argv[1:]))


if __name__ == "__main__":
    main()
