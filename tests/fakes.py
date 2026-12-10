"""Test doubles: a fake urllib opener for the HTTP client, a fake HTTP client for the API
clients, and in-memory Audiobookshelf and Readwise for the sync."""

import dataclasses
import io
import json
import urllib.error
from email.message import Message

from abs_readwise.http import HttpError
from abs_readwise.models import ReadwiseBook, ReadwiseSession


class FakeAbs:
    def __init__(self, sessions=(), progress=None):
        self.sessions = list(sessions)
        self.progress_by_item = dict(progress or {})

    def me(self):
        return "reader"

    def listening_sessions(self):
        return list(self.sessions)

    def progress(self, item_id):
        return self.progress_by_item.get(item_id)


class FakeReadwise:
    """An in-memory Readwise library. `writes` lists every change, in order."""

    def __init__(self, books=()):
        self.books = {b.id: b for b in books}
        self.recorded = []  # ReadwiseSession
        self.items_sent = []  # the session payloads, in order
        self.writes = []
        self.next_id = 1000
        self.existing_for_add = None  # book id that add_book reports as "existing"
        self.refuse_length = set()  # book ids whose length change fails
        self.refuse_status = set()  # book ids whose shelf change fails
        self.raise_on_update = {}  # book id -> exception update_book raises
        self.fail_add_sessions_call = None  # 1-based call number that raises
        self.item_errors = {}  # (call number, item index) -> error code
        self.add_sessions_calls = 0
        self.finished_dates = {}

    def check(self):
        pass

    def library(self):
        return [b for b in self.books.values() if b.status != "deleted"]

    def add_book(self, *, isbn, asin, title, author):
        # As the docs say: a new book lands on want_to_read; a book already there keeps its shelf
        self.writes.append(("add_book", title))
        if self.existing_for_add is not None:
            return self.existing_for_add, "existing", None
        self.next_id += 1
        self.books[self.next_id] = ReadwiseBook(self.next_id, title, author, "want_to_read", None, isbn, asin)
        return self.next_id, "created", None

    def update_book(self, book_id, **fields):
        self.writes.append(("update_book", book_id, fields))
        if book_id in self.raise_on_update:
            raise self.raise_on_update[book_id]
        if "manual_total_seconds" in fields and book_id in self.refuse_length:
            return "invalid_value"
        if "status" in fields and book_id in self.refuse_status:
            return "invalid_value"
        book = self.books[book_id]
        if "status" in fields:
            book = dataclasses.replace(book, status=fields["status"])
        if "manual_total_seconds" in fields:
            book = dataclasses.replace(book, manual_total_seconds=fields["manual_total_seconds"])
        if "finished_reading_at" in fields:
            self.finished_dates[book_id] = fields["finished_reading_at"]
        self.books[book_id] = book
        return None

    def sessions(self, book_id, after, before):
        return [s for s in self.recorded
                if s.book_id == book_id and after <= s.started_at < before and not s.is_deleted]

    def add_sessions(self, items):
        from datetime import datetime
        assert len(items) <= 10
        self.add_sessions_calls += 1
        call = self.add_sessions_calls
        self.writes.append(("add_sessions", len(items)))
        if call == self.fail_add_sessions_call:
            raise HttpError("POST", "/books/api/v1/sessions", 500)
        results = []
        for index, item in enumerate(items):
            code = self.item_errors.get((call, index))
            if code:
                results.append((None, code))
                continue
            self.next_id += 1
            self.items_sent.append(item)
            self.recorded.append(ReadwiseSession(
                self.next_id, item["book_id"],
                datetime.fromisoformat(item["started_at"]), datetime.fromisoformat(item["ended_at"]),
                item["format"], False))
            results.append((self.next_id, None))
        return results


class FakeResponse:
    def __init__(self, status: int, body: bytes, headers: dict[str, str] | None = None):
        self.status = status
        self._body = body
        self.headers = Message()
        for key, value in (headers or {}).items():
            self.headers[key] = value

    def read(self) -> bytes:
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class FakeHttp:
    """Stands in for abs_readwise.http.Http. `answer(method, url, params, body)` returns the
    response or raises. Every call is recorded."""

    def __init__(self, answer):
        self.answer = answer
        self.calls = []

    def request(self, method, url, *, headers, params=None, body=None):
        self.calls.append({"method": method, "url": url, "headers": headers, "params": params, "body": body})
        return self.answer(method, url, params, body)


class FakeOpener:
    """Stands in for urllib.request.urlopen. Each queued answer is (status, json_or_bytes,
    headers) or an exception to raise. Statuses of 400 and above raise HTTPError, as urlopen
    does."""

    def __init__(self, *answers):
        self.answers = list(answers)
        self.requests = []

    def __call__(self, request, timeout=None):
        self.requests.append(request)
        answer = self.answers.pop(0)
        if isinstance(answer, BaseException):
            raise answer
        status, body, headers = (answer + (None,))[:3] if len(answer) == 2 else answer
        if not isinstance(body, bytes):
            body = json.dumps(body).encode() if body is not None else b""
        if status >= 400:
            hdrs = Message()
            for key, value in (headers or {}).items():
                hdrs[key] = value
            raise urllib.error.HTTPError(request.full_url, status, "error", hdrs, io.BytesIO(body))
        return FakeResponse(status, body, headers)
