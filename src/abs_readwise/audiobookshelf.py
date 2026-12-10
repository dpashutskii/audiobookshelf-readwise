"""Audiobookshelf API: the signed-in user's listening sessions and progress."""

from datetime import UTC, datetime

from .http import Http, HttpError
from .models import AbsSession, Progress

PAGE_SIZE = 100


class AbsClient:
    def __init__(self, base_url: str, api_key: str, http: Http):
        self.base = base_url.rstrip("/")
        self.headers = {"Authorization": f"Bearer {api_key}"}
        self.http = http

    def _get(self, path: str, params: dict | None = None):
        return self.http.request("GET", f"{self.base}{path}", headers=self.headers, params=params)

    def me(self) -> str:
        return self._get("/api/me").get("username", "")

    def listening_sessions(self) -> list[AbsSession]:
        # Each page is sorted afresh by last update, so a session updated while paging can show up
        # twice: keep its newest copy, or its listening would count double
        by_id: dict[str, AbsSession] = {}
        page = 0
        while True:
            data = self._get("/api/me/listening-sessions", {"itemsPerPage": PAGE_SIZE, "page": page})
            for session in (_session(raw) for raw in data.get("sessions") or []):
                kept = by_id.get(session.id)
                if kept is None or session.updated_at > kept.updated_at:
                    by_id[session.id] = session
            if page + 1 >= (data.get("numPages") or 0):
                return list(by_id.values())
            page += 1

    def progress(self, item_id: str) -> Progress | None:
        try:
            data = self._get(f"/api/me/progress/{item_id}")
        except HttpError as err:
            if err.status == 404:
                return None
            raise
        return Progress(bool(data.get("isFinished")), _time(data.get("finishedAt")))


def _session(raw: dict) -> AbsSession:
    meta = raw.get("mediaMetadata") or {}
    authors = tuple(
        name for name in (
            (a.get("name") if isinstance(a, dict) else a) for a in (meta.get("authors") or [])
        ) if isinstance(name, str) and name.strip()
    )
    if not authors and raw.get("displayAuthor"):
        authors = tuple(n.strip() for n in raw["displayAuthor"].split(",") if n.strip())
    return AbsSession(
        id=raw["id"],
        item_id=raw["libraryItemId"],
        media_type=raw.get("mediaType") or "book",
        title=meta.get("title") or raw.get("displayTitle") or "",
        subtitle=meta.get("subtitle") or None,
        authors=authors,
        isbn=meta.get("isbn") or None,
        asin=meta.get("asin") or None,
        duration=float(raw.get("duration") or 0),
        start_pos=float(raw.get("startTime") or 0),
        end_pos=float(raw.get("currentTime") or 0),
        listened=float(raw.get("timeListening") or 0),
        started_at=_time(raw.get("startedAt")),
        updated_at=_time(raw.get("updatedAt")),
    )


def _time(ms) -> datetime | None:
    if ms is None:
        return None
    return datetime.fromtimestamp(ms / 1000, tz=UTC)
