"""Types shared by every module. Datetimes are timezone-aware UTC; positions, listened time and
durations are float seconds."""

from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True)
class AbsSession:
    """One Audiobookshelf listening session, as the API reports it."""

    id: str
    item_id: str
    media_type: str  # "book" or "podcast"
    title: str
    subtitle: str | None
    authors: tuple[str, ...]
    isbn: str | None
    asin: str | None
    duration: float
    start_pos: float
    end_pos: float
    listened: float
    started_at: datetime
    updated_at: datetime


@dataclass(frozen=True)
class Mark:
    """How much of one Audiobookshelf session has been handled already."""

    session_id: str
    item_id: str
    end_pos: float
    listened: float
    updated_at: datetime


@dataclass(frozen=True)
class Piece:
    """The not-yet-handled part of one Audiobookshelf session. It ends where the session ends:
    at session.updated_at, at position session.end_pos."""

    session: AbsSession
    started_at: datetime
    start_pos: float
    listened: float


@dataclass(frozen=True)
class Sitting:
    """One sitting of listening: what becomes one Readwise session."""

    item_id: str
    pieces: tuple[Piece, ...]
    started_at: datetime
    ended_at: datetime
    seconds_at_start: int
    seconds_at_end: int
    listened: float
    paused_seconds: int
    skip: str | None  # None, "short" or "too_long"


@dataclass(frozen=True)
class ReadwiseBook:
    id: int
    title: str
    author: str
    status: str
    manual_total_seconds: int | None
    isbn: str | None
    asin: str | None


@dataclass(frozen=True)
class ReadwiseSession:
    id: int
    book_id: int
    started_at: datetime
    ended_at: datetime
    format: str
    is_deleted: bool


@dataclass(frozen=True)
class Progress:
    is_finished: bool
    finished_at: datetime | None


@dataclass(frozen=True)
class ItemState:
    """What the sync knows about one Audiobookshelf book."""

    item_id: str
    book_id: int | None
    matched_by: str | None  # "link", "isbn", "asin", "title" or "added"
    length_done: bool
    start_moved: bool
    finish_done: bool
