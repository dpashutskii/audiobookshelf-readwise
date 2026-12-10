from datetime import UTC, datetime

import pytest

from abs_readwise.audiobookshelf import AbsClient
from abs_readwise.http import HttpError
from abs_readwise.models import Progress
from fakes import FakeHttp

BASE = "https://abs.example.com"


def raw_session(n, **overrides):
    session = {
        "id": f"play_{n}",
        "libraryItemId": "li_a",
        "mediaType": "book",
        "mediaMetadata": {
            "title": "Book A",
            "subtitle": "A Story",
            "authors": [{"id": "au_1", "name": "Jane Doe"}],
            "isbn": "",
            "asin": "B000TEST01",
        },
        "displayTitle": "Book A",
        "displayAuthor": "Jane Doe",
        "duration": 36000.5,
        "startTime": 100.0,
        "currentTime": 1900.0,
        "timeListening": 1750.0,
        "startedAt": 1764572400000,  # 2025-12-01T07:00:00Z
        "updatedAt": 1764574200000,  # 2025-12-01T07:30:00Z
    }
    session.update(overrides)
    return session


def paged(pages):
    def answer(method, url, params, body):
        page = params["page"]
        return {"total": 9, "numPages": len(pages), "page": page, "itemsPerPage": 100, "sessions": pages[page]}
    return answer


def test_pages_until_num_pages():
    http = FakeHttp(paged([[raw_session(1)], [raw_session(2)], [raw_session(3)]]))
    sessions = AbsClient(BASE, "key", http).listening_sessions()
    assert [s.id for s in sessions] == ["play_1", "play_2", "play_3"]
    assert [c["params"]["page"] for c in http.calls] == [0, 1, 2]
    assert all(c["params"]["itemsPerPage"] == 100 for c in http.calls)
    assert http.calls[0]["url"] == f"{BASE}/api/me/listening-sessions"
    assert http.calls[0]["headers"] == {"Authorization": "Bearer key"}


def test_no_sessions_is_one_request():
    def answer(method, url, params, body):
        return {"total": 0, "numPages": 0, "page": 0, "itemsPerPage": 100, "sessions": []}
    http = FakeHttp(answer)
    assert AbsClient(BASE, "key", http).listening_sessions() == []
    assert len(http.calls) == 1


def test_session_fields():
    [session] = AbsClient(BASE, "k", FakeHttp(paged([[raw_session(1)]]))).listening_sessions()
    assert session.item_id == "li_a"
    assert session.media_type == "book"
    assert session.title == "Book A"
    assert session.subtitle == "A Story"
    assert session.authors == ("Jane Doe",)
    assert session.isbn is None
    assert session.asin == "B000TEST01"
    assert session.duration == 36000.5
    assert (session.start_pos, session.end_pos, session.listened) == (100.0, 1900.0, 1750.0)
    assert session.started_at == datetime(2025, 12, 1, 7, 0, tzinfo=UTC)
    assert session.updated_at == datetime(2025, 12, 1, 7, 30, tzinfo=UTC)


def test_session_without_authors_parses():
    meta_without_authors = {"title": "Book B"}
    raw = raw_session(1, mediaMetadata=meta_without_authors, displayAuthor="Jane Doe, John Roe")
    [session] = AbsClient(BASE, "k", FakeHttp(paged([[raw]]))).listening_sessions()
    assert session.authors == ("Jane Doe", "John Roe")
    assert session.isbn is None and session.asin is None and session.subtitle is None

    raw = raw_session(1, mediaMetadata=None, displayAuthor=None, displayTitle="Book C")
    [session] = AbsClient(BASE, "k", FakeHttp(paged([[raw]]))).listening_sessions()
    assert session.authors == ()
    assert session.title == "Book C"


def test_authors_as_plain_strings():
    raw = raw_session(1, mediaMetadata={"title": "Book D", "authors": ["Ann Lee"]})
    [session] = AbsClient(BASE, "k", FakeHttp(paged([[raw]]))).listening_sessions()
    assert session.authors == ("Ann Lee",)


def test_me_returns_username():
    http = FakeHttp(lambda *a: {"id": "u1", "username": "reader"})
    assert AbsClient(BASE, "k", http).me() == "reader"
    assert http.calls[0]["url"] == f"{BASE}/api/me"


def test_progress_finished():
    def answer(method, url, params, body):
        assert url == f"{BASE}/api/me/progress/li_a"
        return {"libraryItemId": "li_a", "isFinished": True, "finishedAt": 1764574200000}
    assert AbsClient(BASE, "k", FakeHttp(answer)).progress("li_a") == Progress(
        True, datetime(2025, 12, 1, 7, 30, tzinfo=UTC)
    )


def test_progress_not_finished():
    answer = lambda *a: {"isFinished": False, "finishedAt": None}
    assert AbsClient(BASE, "k", FakeHttp(answer)).progress("li_a") == Progress(False, None)


def test_progress_404_is_none():
    def answer(method, url, params, body):
        raise HttpError("GET", "/api/me/progress/li_a", 404)
    assert AbsClient(BASE, "k", FakeHttp(answer)).progress("li_a") is None


def test_progress_other_errors_raise():
    def answer(method, url, params, body):
        raise HttpError("GET", "/api/me/progress/li_a", 500)
    with pytest.raises(HttpError):
        AbsClient(BASE, "k", FakeHttp(answer)).progress("li_a")


def test_session_listed_twice_across_pages_counts_once():
    # Audiobookshelf re-sorts by updatedAt on every page: a session updated while paging moves
    first = raw_session(1, timeListening=600.0, updatedAt=1764574200000)
    later = raw_session(1, timeListening=900.0, updatedAt=1764574500000)
    client = AbsClient(BASE, "k", FakeHttp(paged([[first, raw_session(2)], [later]])))
    sessions = client.listening_sessions()
    assert [s.id for s in sessions] == ["play_1", "play_2"]
    assert sessions[0].listened == 900.0
