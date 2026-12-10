import json
import urllib.error

import pytest

from abs_readwise.http import AuthError, Http, HttpError
from fakes import FakeOpener


def make(opener, sleeps=None):
    return Http("audiobookshelf-readwise/test", sleep=(sleeps.append if sleeps is not None else None), opener=opener)


def test_get_json_and_headers():
    opener = FakeOpener((200, {"ok": True}))
    http = make(opener)
    result = http.request(
        "GET", "https://h.example/api/x", headers={"Authorization": "Bearer k"},
        params={"page": 2, "ids": [1, 2]},
    )
    assert result == {"ok": True}
    request = opener.requests[0]
    assert request.get_method() == "GET"
    assert request.full_url == "https://h.example/api/x?page=2&ids=1&ids=2"
    assert request.get_header("User-agent") == "audiobookshelf-readwise/test"
    assert request.get_header("Authorization") == "Bearer k"


def test_post_sends_json_body():
    opener = FakeOpener((200, {"results": []}))
    make(opener).request("POST", "https://h.example/x", headers={}, body={"items": [1]})
    request = opener.requests[0]
    assert request.get_method() == "POST"
    assert request.get_header("Content-type") == "application/json"
    assert json.loads(request.data) == {"items": [1]}


def test_empty_body_is_none():
    assert make(FakeOpener((204, b""))).request("DELETE", "https://h.example/x", headers={}) is None


def test_429_waits_retry_after_then_retries():
    sleeps = []
    opener = FakeOpener((429, b"", {"Retry-After": "7"}), (200, {"ok": 1}))
    assert make(opener, sleeps).request("GET", "https://h.example/x", headers={}) == {"ok": 1}
    assert sleeps == [7]


def test_429_default_and_cap():
    sleeps = []
    opener = FakeOpener((429, b""), (429, b"", {"Retry-After": "900"}), (200, {}))
    make(opener, sleeps).request("GET", "https://h.example/x", headers={})
    assert sleeps == [60, 300]


def test_429_gives_up_after_3_retries():
    sleeps = []
    opener = FakeOpener(*[(429, b"", {"Retry-After": "1"})] * 4)
    with pytest.raises(HttpError) as err:
        make(opener, sleeps).request("GET", "https://h.example/x", headers={})
    assert err.value.status == 429
    assert sleeps == [1, 1, 1]


def test_401_raises_auth_error():
    with pytest.raises(AuthError) as err:
        make(FakeOpener((401, b""))).request("GET", "https://h.example/x", headers={})
    assert err.value.status == 401


def test_error_message_has_no_secrets():
    opener = FakeOpener((500, b"Token SECRET leaked"))
    with pytest.raises(HttpError) as err:
        make(opener).request(
            "GET", "https://h.example/x?token=SECRET", headers={"Authorization": "Token SECRET"}
        )
    assert "SECRET" not in str(err.value)
    assert str(err.value) == "GET /x: 500"


def test_network_error_becomes_http_error():
    opener = FakeOpener(urllib.error.URLError("connection refused"))
    with pytest.raises(HttpError) as err:
        make(opener).request("GET", "https://h.example/api/me", headers={})
    assert err.value.status is None
    assert "GET /api/me" in str(err.value)


def test_bad_json_becomes_http_error():
    with pytest.raises(HttpError):
        make(FakeOpener((200, b"<html>"))).request("GET", "https://h.example/x", headers={})


def test_error_code_from_body():
    opener = FakeOpener((400, {"error": {"code": "invalid_value", "message": "nope"}}))
    with pytest.raises(HttpError) as err:
        make(opener).request("POST", "https://h.example/x", headers={}, body={})
    assert err.value.code == "invalid_value"


def test_invalid_header_never_shows_the_token():
    # urllib rejects a header with a line break before connecting, quoting the value
    def opener(request, timeout):
        raise ValueError("Invalid header value b'Token SECRET1\\nSECRET2'")

    with pytest.raises(HttpError) as caught:
        make(opener).request("GET", "https://h.example/books/api/v1/books",
                             headers={"Authorization": "Token SECRET1\nSECRET2"})
    assert "SECRET" not in str(caught.value)
    assert caught.value.__cause__ is None and caught.value.__suppress_context__


def test_bad_url_is_an_http_error():
    with pytest.raises(HttpError):
        make(FakeOpener()).request("GET", "abs.example/api/me", headers={})
