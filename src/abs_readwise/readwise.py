"""Readwise Books API: the library, books and reading sessions.

Batch endpoints answer 200 even when single items fail, so every call here returns a result per
item. List endpoints page with `next`, a full URL that is followed only on the same base."""

from datetime import UTC, datetime

from .http import Http
from .models import ReadwiseBook, ReadwiseSession

BASE = "https://readwise.io/books/api/v1/"
PAGE_SIZE = 1000
MAX_BATCH = 10


def iso(moment: datetime) -> str:
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


class ReadwiseClient:
    def __init__(self, token: str, http: Http, base: str = BASE):
        self.base = base
        self.headers = {"Authorization": f"Token {token}"}
        self.http = http

    def _call(self, method: str, path: str, *, params: dict | None = None, body: object | None = None):
        return self.http.request(method, f"{self.base}{path}", headers=self.headers, params=params, body=body)

    def _pages(self, path: str, params: dict) -> list[dict]:
        rows: list[dict] = []
        data = self._call("GET", path, params=params)
        while True:
            rows.extend(data.get("results") or [])
            next_url = data.get("next")
            if not next_url:
                return rows
            if not next_url.startswith(self.base):
                # The token goes with every page, so only follow pages on Readwise itself
                raise ValueError("Readwise sent a next-page link to another host")
            data = self.http.request("GET", next_url, headers=self.headers)

    def check(self) -> None:
        self._call("GET", "books", params={"limit": 1})

    def library(self) -> list[ReadwiseBook]:
        return [_book(raw) for raw in self._pages("books", {"limit": PAGE_SIZE}) if raw.get("status") != "deleted"]

    def add_book(self, *, isbn: str | None, asin: str | None, title: str,
                 author: str) -> tuple[int | None, str | None, str | None]:
        """Only the product is sent. A new book lands on want_to_read; a book already in the library
        keeps its shelf, length and dates, because Readwise applies any field sent to it."""
        if isbn:
            product = {"isbn": isbn}
        elif asin:
            product = {"asin": asin}
        else:
            product = {"title": title, "author": author}
        [result] = _results(self._call("POST", "books", body={"items": [{"product": product}]}), 1)
        if result.get("status") == "error" or not result.get("book_id"):
            return None, None, _code(result)
        return result["book_id"], result.get("status"), None

    def update_book(self, book_id: int, **fields) -> str | None:
        item = {"id": book_id}
        for key, value in fields.items():
            item[key] = iso(value) if isinstance(value, datetime) else value
        [result] = _results(self._call("PATCH", "books", body={"items": [item]}), 1)
        return _code(result) if result.get("status") != "updated" else None

    def sessions(self, book_id: int, after: datetime, before: datetime) -> list[ReadwiseSession]:
        params = {
            "book_ids": str(book_id),
            "started_after": iso(after),
            "started_before": iso(before),
            "include_deleted": "false",
            "limit": PAGE_SIZE,
        }
        # A session with no end is still running in the Readwise app, so it isn't recorded yet
        return [_session(raw) for raw in self._pages("sessions", params) if raw.get("ended_at")]

    def add_sessions(self, items: list[dict]) -> list[tuple[int | None, str | None]]:
        if len(items) > MAX_BATCH:
            raise ValueError(f"at most {MAX_BATCH} sessions per request")
        results = _results(self._call("POST", "sessions", body={"items": items}), len(items))
        return [
            (r["session_id"], None) if r.get("session_id") and r.get("status") != "error" else (None, _code(r))
            for r in results
        ]


def _results(data, count: int) -> list[dict]:
    results = list((data or {}).get("results") or [])
    # A short answer must not let an item pass as accepted
    results += [{"status": "error", "error": {"code": "no_result"}}] * (count - len(results))
    return results[:count]


def _code(result: dict) -> str:
    error = result.get("error")
    if isinstance(error, dict) and isinstance(error.get("code"), str):
        return error["code"]
    if isinstance(error, str) and error:
        return error
    return "unknown_error"


def _book(raw: dict) -> ReadwiseBook:
    product = raw.get("product") or {}
    return ReadwiseBook(
        id=raw["id"],
        title=raw.get("title") or "",
        author=raw.get("author") or "",
        status=raw.get("status") or "unsorted",
        manual_total_seconds=raw.get("manual_total_seconds"),
        isbn=product.get("isbn") or None,
        asin=product.get("asin") or None,
    )


def _session(raw: dict) -> ReadwiseSession:
    return ReadwiseSession(
        id=raw["id"],
        book_id=raw["book_id"],
        started_at=datetime.fromisoformat(raw["started_at"]).astimezone(UTC),
        ended_at=datetime.fromisoformat(raw["ended_at"]).astimezone(UTC),
        format=raw.get("format") or "",
        is_deleted=bool(raw.get("is_deleted")),
    )
