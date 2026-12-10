"""A small JSON HTTP client on urllib. Errors name the method and the URL path only, never the
query string, headers or body, so tokens can't end up in logs."""

import json
import time
import urllib.error
import urllib.parse
import urllib.request

RETRIES_429 = 3
DEFAULT_WAIT = 60
MAX_WAIT = 300


class HttpError(Exception):
    def __init__(self, method: str, path: str, status: int | None, code: str | None = None,
                 reason: str | None = None):
        self.method = method
        self.path = path
        self.status = status
        self.code = code
        detail = str(status) if status is not None else (reason or "network error")
        super().__init__(f"{method} {path}: {detail}")


class AuthError(HttpError):
    """401 or 403: the token or key was rejected."""


class Http:
    def __init__(self, user_agent: str, *, timeout: float = 30, sleep=None, opener=None):
        self.user_agent = user_agent
        self.timeout = timeout
        self._sleep = sleep if sleep is not None else time.sleep
        self._open = opener if opener is not None else urllib.request.urlopen

    def request(self, method: str, url: str, *, headers: dict[str, str],
                params: dict | None = None, body: object | None = None) -> object | None:
        path = urllib.parse.urlsplit(url).path or "/"
        if params:
            url = f"{url}?{urllib.parse.urlencode(params, doseq=True)}"
        data = json.dumps(body).encode() if body is not None else None
        all_headers = {"User-Agent": self.user_agent, "Accept": "application/json", **headers}
        if data is not None:
            all_headers["Content-Type"] = "application/json"

        for attempt in range(RETRIES_429 + 1):
            try:
                request = urllib.request.Request(url, data=data, headers=all_headers, method=method)
                with self._open(request, timeout=self.timeout) as response:
                    raw = response.read()
            except ValueError:
                # A bad URL, or a header urllib refuses; its message would quote the header (the token)
                raise HttpError(method, path, None, reason="invalid request (check the address and keys)") from None
            except urllib.error.HTTPError as err:
                if err.code == 429 and attempt < RETRIES_429:
                    self._sleep(_retry_after(err.headers.get("Retry-After")))
                    continue
                code = _error_code(err)
                cls = AuthError if err.code in (401, 403) else HttpError
                raise cls(method, path, err.code, code) from None
            except (urllib.error.URLError, TimeoutError, OSError) as err:
                reason = getattr(err, "reason", None) or type(err).__name__
                raise HttpError(method, path, None, reason=str(reason)) from None
            if not raw.strip():
                return None
            try:
                return json.loads(raw)
            except ValueError:
                raise HttpError(method, path, None, reason="response is not JSON") from None
        raise AssertionError("unreachable")


def _retry_after(value: str | None) -> int:
    try:
        wait = int(value) if value is not None else DEFAULT_WAIT
    except ValueError:
        wait = DEFAULT_WAIT
    return max(0, min(wait, MAX_WAIT))


def _error_code(err: urllib.error.HTTPError) -> str | None:
    try:
        payload = json.loads(err.read() or b"null")
    except (ValueError, OSError):
        return None
    if isinstance(payload, dict) and isinstance(payload.get("error"), dict):
        code = payload["error"].get("code")
        return code if isinstance(code, str) else None
    return None
