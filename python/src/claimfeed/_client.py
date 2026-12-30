from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Iterator
from datetime import date
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from ._types import Account, Claim, ClaimDetail, Connection, GroupBy, Spending

__version__ = "0.1.0"

DEFAULT_BASE_URL = "https://claimfeed.app/api/v1"
SAMPLE_KEY = "cfk_SAMPLE-invented-claims-only-not-a-real-key"
PAGE_SIZE = 200
MAX_RETRY_WAIT = 30  # the longest Retry-After, in seconds, that a call waits out


class ClaimFeedError(Exception):
    """A request failed. ``status`` and ``code`` are None when no answer came."""

    def __init__(self, message: str, *, status: int | None = None, code: str | None = None,
                 retry_after: int | None = None):
        super().__init__(message)
        self.status = status
        self.code = code
        self.retry_after = retry_after


class TooManyClaimsError(ClaimFeedError):
    """2,000 or more claims match. Read one year at a time with from_date and to_date."""


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Leave a redirect as an error, so the key is never sent on to another address."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _opener(base_url: str) -> urllib.request.OpenerDirector:
    """Check the address before any key is sent to it."""
    try:
        parts = urllib.parse.urlsplit(base_url)
        host = parts.hostname
        parts.port  # raises ValueError if it is not a number
    except ValueError:
        host = None
    if not host or "@" in parts.netloc:
        raise ValueError("base_url is not a usable address")
    if parts.scheme == "https":
        return urllib.request.build_opener(_NoRedirect)
    if parts.scheme == "http" and host in ("localhost", "127.0.0.1"):
        # No proxy: plain http must not leave this machine.
        return urllib.request.build_opener(_NoRedirect, urllib.request.ProxyHandler({}))
    raise ValueError("base_url must start with https:// (http:// only for localhost)")


class ClaimFeed:
    """A read-only client. ``key`` defaults to the CLAIMFEED_KEY environment variable.

    To try it without an account, use ``ClaimFeed.sample()``: every claim is invented.
    """

    def __init__(self, key: str | None = None, *, base_url: str = DEFAULT_BASE_URL,
                 timeout: float = 60):
        key = (key if key is not None else os.environ.get("CLAIMFEED_KEY", "")).strip()
        if not key:
            raise ValueError(
                "No API key. Pass key=... or set CLAIMFEED_KEY. Create a key at "
                "https://claimfeed.app/account, or use ClaimFeed.sample() for invented claims."
            )
        if not all(33 <= ord(c) <= 126 for c in key):
            raise ValueError("The API key has a space or another character that no key has.")
        self._key = key
        self._base_url = base_url.rstrip("/")
        self._open = _opener(self._base_url).open
        self._timeout = timeout

    @classmethod
    def sample(cls, **options: Any) -> ClaimFeed:
        """A client for the public sample: a year of invented claims, no account needed."""
        return cls(SAMPLE_KEY, **options)

    def __repr__(self) -> str:  # never show the key
        return f"<ClaimFeed {self._base_url}>"

    def me(self) -> Account:
        """The account behind the key."""
        return self._get("/me")

    def connections(self) -> list[Connection]:
        """Your insurer connections and when each was last read."""
        return self._get("/connections")["connections"]

    def claims(self, *, from_date: str | date | None = None, to_date: str | date | None = None,
               connection_id: str | None = None) -> Iterator[Claim]:
        """Every matching claim with its line items, following pages for you.

        Dates are service dates, inclusive. A date filter leaves out claims that
        have no service date.
        """
        params = _params(from_date=from_date, to_date=to_date, connection_id=connection_id)
        params.update(include="lines", page_size=PAGE_SIZE)
        seen: set[str] = set()
        page = 1
        while True:
            answer = self._get("/claims", {**params, "page": page})
            if (answer.get("withheld_on_page") or {}).get("count"):
                raise ClaimFeedError("Some claims could not be read just now. Try again later.")
            for claim in answer["claims"]:
                if claim["id"] not in seen:  # a new claim can shift a row to the next page
                    seen.add(claim["id"])
                    yield claim
            if not answer["has_next"]:
                return
            page += 1

    def claim(self, claim_id: str) -> ClaimDetail:
        """One claim, with its line items and the names of its documents."""
        if not claim_id or claim_id in (".", ".."):
            raise ValueError("claim_id is not a claim id")
        return self._get("/claims/" + urllib.parse.quote(claim_id, safe=""))["claim"]

    def spending(self, group_by: GroupBy = "year", *, from_date: str | date | None = None,
                 to_date: str | date | None = None) -> Spending:
        """Totals grouped by "year", "patient" or "provider"."""
        return self._get("/spending", _params(group_by=group_by, from_date=from_date, to_date=to_date))

    def _get(self, path: str, params: dict[str, Any] | None = None) -> Any:
        url = self._base_url + path + ("?" + urllib.parse.urlencode(params) if params else "")
        request = urllib.request.Request(url, headers={
            "Authorization": "Bearer " + self._key,
            "Accept": "application/json",
            "User-Agent": "claimfeed-python/" + __version__,
        })
        attempt = 0
        while True:
            attempt += 1
            try:
                with self._open(request, timeout=self._timeout) as answer:
                    return json.load(answer)
            except urllib.error.HTTPError as error:
                with error:
                    failure = _failure(error)
                if error.code == 429 and attempt == 1 and failure.retry_after is not None \
                        and failure.retry_after <= MAX_RETRY_WAIT:
                    time.sleep(failure.retry_after)
                    continue
                if error.code >= 500 and attempt < 3:
                    time.sleep(attempt)
                    continue
                raise failure from None
            except json.JSONDecodeError:
                raise ClaimFeedError(f"{self._base_url} did not answer with JSON.") from None
            except OSError as error:  # URLError and timeouts included
                reason = getattr(error, "reason", None) or error
                raise ClaimFeedError(f"Could not reach {self._base_url}: {reason}") from None


def _params(**values: Any) -> dict[str, Any]:
    return {k: v.isoformat() if isinstance(v, date) else v for k, v in values.items() if v is not None}


def _failure(error: urllib.error.HTTPError) -> ClaimFeedError:
    status = error.code
    if 300 <= status < 400:
        return ClaimFeedError(f"The server answered with a redirect ({status}). It was not followed.",
                              status=status)
    try:
        body = json.load(error)["error"]
        code, message = str(body["code"]), str(body["message"])
    except Exception:
        code, message = None, f"ClaimFeed answered with status {status}."
    try:
        retry_after = max(0, int(error.headers.get("Retry-After", "")))
    except ValueError:
        retry_after = None
    kind = TooManyClaimsError if code == "invalid_request" and "2,000 or more" in message else ClaimFeedError
    return kind(message, status=status, code=code, retry_after=retry_after)
