"""Turn Audiobookshelf listening sessions into sittings: what becomes one Readwise session each.

Pure functions, no I/O. The rules (spec "One check", steps 2-4):
- only the part of a session not handled yet counts (a session can grow after it was sent);
- pieces of one book less than JOIN_GAP apart are one sitting (apps split a sitting sometimes);
- a sitting is ready once its last piece has been quiet for `quiet`;
- Readwise counts audio covered, so positions are used only when they fit the time listened at a
  plausible speed; after a jump or a rewind the sitting is the time listened, ending where it ended.
"""

from datetime import datetime, timedelta

from .models import AbsSession, Mark, Piece, Sitting

JOIN_GAP = timedelta(minutes=5)
MIN_LISTEN = 60
MIN_SPEED = 0.5
MAX_SPEED = 3.5
MAX_WALL = timedelta(hours=24)


def pieces(sessions: list[AbsSession], marks: dict[str, Mark], since: datetime | None) -> list[Piece]:
    result = []
    for session in sessions:
        if session.media_type != "book":
            continue
        if since is not None and session.started_at < since:
            continue
        mark = marks.get(session.id)
        if mark is None:
            result.append(Piece(session, session.started_at, session.start_pos, session.listened))
        elif session.updated_at > mark.updated_at and session.listened > mark.listened:
            result.append(Piece(session, mark.updated_at, mark.end_pos, session.listened - mark.listened))
    return result


def build_sittings(all_pieces: list[Piece], now: datetime, quiet: timedelta) -> tuple[list[Sitting], int]:
    groups: list[list[Piece]] = []
    by_item: dict[str, list[Piece]] = {}
    for piece in all_pieces:
        by_item.setdefault(piece.session.item_id, []).append(piece)
    for item_pieces in by_item.values():
        item_pieces.sort(key=lambda p: p.started_at)
        current = [item_pieces[0]]
        for piece in item_pieces[1:]:
            if piece.started_at - current[-1].session.updated_at < JOIN_GAP:
                current.append(piece)
            else:
                groups.append(current)
                current = [piece]
        groups.append(current)

    ready, waiting = [], 0
    for group in groups:
        if now - group[-1].session.updated_at < quiet:
            waiting += len(group)
        else:
            ready.append(_sitting(group))
    ready.sort(key=lambda s: s.started_at)
    return ready, waiting


def _sitting(group: list[Piece]) -> Sitting:
    first, last = group[0], group[-1]
    started_at, ended_at = first.started_at, last.session.updated_at
    listened = sum(p.listened for p in group)
    start, end = first.start_pos, last.session.end_pos
    if not MIN_SPEED * listened <= end - start <= MAX_SPEED * listened:
        start = max(0.0, end - listened)
    wall = ended_at - started_at
    skip = "short" if listened < MIN_LISTEN else "too_long" if wall > MAX_WALL else None
    return Sitting(
        item_id=first.session.item_id,
        pieces=tuple(group),
        started_at=started_at,
        ended_at=ended_at,
        seconds_at_start=round(start),
        seconds_at_end=round(end),
        listened=listened,
        paused_seconds=max(0, round(wall.total_seconds() - listened)),
        skip=skip,
    )
