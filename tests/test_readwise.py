from datetime import UTC, datetime

import pytest

from abs_readwise.models import ReadwiseBook, ReadwiseSession
from abs_readwise.readwise import BASE, ReadwiseClient
from fakes import FakeHttp


def book(n, status="want_to_read", product=True, **overrides):
    raw = {
        "id": n,
        "title": f"Book {n}",
        "author": "Jane Doe",
        "status": status,
        "manual_total_seconds": None,
        "product": {"isbn": f"97800000000{n:02d}", "asin": f"B0000000{n:02d}"} if product else None,
    }
    raw.update(overrides)
    return raw


def test_auth_header_and_base():
    http = FakeHttp(lambda *a: {"results": [], "next": None})
    ReadwiseClient("t", http).check()
    call = http.calls[0]
    assert BASE == "https://readwise.io/books/api/v1/"
    assert call["url"] == f"{BASE}books"
    assert call["params"] == {"limit": 1}
    assert call["headers"] == {"Authorization": "Token t"}


def test_library_follows_next_url_and_drops_deleted():
    next_url = f"{BASE}books?limit=1000&cursor=abc"

    def answer(method, url, params, body):
        if url == f"{BASE}books":
            assert params == {"limit": 1000}
            return {"results": [book(1), book(2, status="deleted")], "next": next_url}
        assert url == next_url and params is None
        return {"results": [book(3, status="finished")], "next": None}

    library = ReadwiseClient("t", FakeHttp(answer)).library()
    assert [b.id for b in library] == [1, 3]
    assert library[1].status == "finished"


def test_next_url_on_another_host_is_refused():
    answer = lambda *a: {"results": [], "next": "https://evil.example/books?cursor=x"}
    with pytest.raises(ValueError):
        ReadwiseClient("t", FakeHttp(answer)).library()


def test_library_reads_product_ids():
    answer = lambda *a: {"results": [book(1, manual_total_seconds=3600), book(2, product=False)], "next": None}
    first, second = ReadwiseClient("t", FakeHttp(answer)).library()
    assert first == ReadwiseBook(1, "Book 1", "Jane Doe", "want_to_read", 3600, "9780000000001", "B000000001")
    assert second.isbn is None and second.asin is None


def test_add_book_prefers_isbn_then_asin_then_title():
    http = FakeHttp(lambda *a: {"results": [{"status": "created", "matched_by": "isbn", "book_id": 7, "error": None}]})
    client = ReadwiseClient("t", http)
    assert client.add_book(isbn="978", asin="B0", title="T", author="A") == (7, "created", None)
    client.add_book(isbn=None, asin="B0", title="T", author="A")
    client.add_book(isbn=None, asin=None, title="T", author="A")
    items = [c["body"]["items"][0] for c in http.calls]
    # Only the product: Readwise applies any other field sent to a book already in the library
    assert items == [{"product": {"isbn": "978"}}, {"product": {"asin": "B0"}},
                     {"product": {"title": "T", "author": "A"}}]
    assert all(c["method"] == "POST" and c["url"] == f"{BASE}books" for c in http.calls)


def test_add_book_error():
    error = {"code": "not_found", "message": "No catalog product matches this book."}
    http = FakeHttp(lambda *a: {"results": [{"status": "error", "matched_by": None, "book_id": None, "error": error}]})
    assert ReadwiseClient("t", http).add_book(
        isbn=None, asin=None, title="T", author="A"
    ) == (None, None, "not_found")


def test_update_book():
    http = FakeHttp(lambda *a: {"results": [{"id": 5, "status": "updated", "error": None}]})
    finished = datetime(2026, 12, 1, 18, 30, tzinfo=UTC)
    assert ReadwiseClient("t", http).update_book(5, status="finished", finished_reading_at=finished) is None
    call = http.calls[0]
    assert call["method"] == "PATCH"
    assert call["body"] == {"items": [{"id": 5, "status": "finished", "finished_reading_at": "2026-12-01T18:30:00Z"}]}


def test_update_book_error_code():
    error = {"code": "invalid_value", "message": "x"}
    http = FakeHttp(lambda *a: {"results": [{"id": 5, "status": "error", "error": error}]})
    assert ReadwiseClient("t", http).update_book(5, manual_total_seconds=10) == "invalid_value"


def test_add_sessions_per_item_results():
    response = {"results": [
        {"status": "created", "session_id": 5, "error": None},
        {"status": "error", "session_id": None, "error": {"code": "invalid_value", "message": "x"}},
    ]}
    http = FakeHttp(lambda *a: response)
    result = ReadwiseClient("t", http).add_sessions([{"book_id": 1}, {"book_id": 1}])
    assert result == [(5, None), (None, "invalid_value")]
    assert http.calls[0]["url"] == f"{BASE}sessions"
    assert http.calls[0]["body"] == {"items": [{"book_id": 1}, {"book_id": 1}]}


def test_add_sessions_short_response_counts_as_errors():
    http = FakeHttp(lambda *a: {"results": [{"status": "created", "session_id": 5, "error": None}]})
    assert ReadwiseClient("t", http).add_sessions([{}, {}]) == [(5, None), (None, "no_result")]


def test_add_sessions_rejects_more_than_10():
    with pytest.raises(ValueError):
        ReadwiseClient("t", FakeHttp(lambda *a: None)).add_sessions([{}] * 11)


def test_sessions_parses_format_and_deleted():
    raw = [
        {"id": 1, "book_id": 9, "started_at": "2026-12-08T07:12:05Z", "ended_at": "2026-12-08T07:58:44Z",
         "format": "audiobook", "is_deleted": False},
        {"id": 2, "book_id": 9, "started_at": "2026-12-08T11:00:00Z", "ended_at": None,
         "format": "ebook", "is_deleted": False},
    ]
    http = FakeHttp(lambda *a: {"results": raw, "next": None})
    after = datetime(2026, 12, 7, tzinfo=UTC)
    before = datetime(2026, 12, 9, tzinfo=UTC)
    sessions = ReadwiseClient("t", http).sessions(9, after, before)
    assert sessions == [ReadwiseSession(
        1, 9, datetime(2026, 12, 8, 7, 12, 5, tzinfo=UTC), datetime(2026, 12, 8, 7, 58, 44, tzinfo=UTC),
        "audiobook", False,
    )]
    assert http.calls[0]["params"] == {
        "book_ids": "9", "started_after": "2026-12-07T00:00:00Z", "started_before": "2026-12-09T00:00:00Z",
        "include_deleted": "false", "limit": 1000,
    }
