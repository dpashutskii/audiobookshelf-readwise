"""One check: Audiobookshelf listening → Readwise sessions, end to end (spec "One check").

Everything sent is recorded right after each accepted batch, so a crash or restart never sends a
sitting twice. Anything that overlaps an audiobook session already in Readwise is skipped as well,
which makes a lost state file harmless."""

import dataclasses
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from .http import AuthError, HttpError
from .matching import find_book
from .models import AbsSession, ItemState, Mark, ReadwiseBook, Sitting
from .readwise import MAX_BATCH, iso
from .sittings import MIN_LISTEN, build_sittings, pieces
from .state import State

START_FROM = {"unsorted", "interested", "want_to_read"}
FINISH_FROM = {"unsorted", "interested", "want_to_read", "currently_reading"}
OVERLAP_WINDOW = timedelta(days=1)
# With POST_TO_FEED on, only sittings that ended this recently are posted, so a first run or a
# catch-up after downtime doesn't flood the feed
POST_WINDOW = timedelta(hours=24)


@dataclass
class Summary:
    sent: int = 0
    waiting: int = 0
    skipped: int = 0
    issues: list[str] = field(default_factory=list)


def marks_for(sitting: Sitting) -> list[Mark]:
    return [Mark(p.session.id, sitting.item_id, p.session.end_pos, p.session.listened, p.session.updated_at)
            for p in sitting.pieces]


def payload(book_id: int, sitting: Sitting, post: bool = False) -> dict:
    return {
        "book_id": book_id,
        "started_at": iso(sitting.started_at),
        "ended_at": iso(sitting.ended_at),
        "format": "audiobook",
        "seconds_at_start": sitting.seconds_at_start,
        "seconds_at_end": sitting.seconds_at_end,
        "paused_seconds": sitting.paused_seconds,
        "publish_to_feed": post,
    }


def describe(sitting: Sitting) -> str:
    return (f"{sitting.started_at:%Y-%m-%d %H:%M}–{sitting.ended_at:%H:%M} UTC, "
            f"{sitting.seconds_at_start}→{sitting.seconds_at_end} s")


def run_check(abs_client, readwise, state: State, links: dict[str, int], *, now: datetime,
              quiet: timedelta, since: datetime | None, dry_run: bool,
              log: Callable[[str], None], post_to_feed: bool = False) -> Summary:
    return _Check(abs_client, readwise, state, links, now, dry_run, log, post_to_feed).run(quiet, since)


class _Check:
    def __init__(self, abs_client, readwise, state, links, now, dry_run, log, post_to_feed=False):
        self.abs = abs_client
        self.rw = readwise
        self.state = state
        self.links = links
        self.now = now
        self.dry_run = dry_run
        self.log = log
        self.summary = Summary()
        self._library: dict[int, ReadwiseBook] | None = None
        self.status_now: dict[int, str] = {}
        self.dry_sent: dict[str, tuple[int | None, str]] = {}  # dry run: item -> (book id, title)
        self.post_to_feed = post_to_feed

    def posts(self, sitting: Sitting) -> bool:
        return self.post_to_feed and self.now - sitting.ended_at <= POST_WINDOW

    def would_send(self, title: str, sitting: Sitting) -> None:
        post = ", and post it" if self.posts(sitting) else ""
        self.log(f'would send "{title}" {describe(sitting)}{post}')

    def library(self) -> dict[int, ReadwiseBook]:
        if self._library is None:
            self._library = {b.id: b for b in self.rw.library()}
            self.status_now = {b.id: b.status for b in self._library.values()}
        return self._library

    def issue(self, text: str) -> None:
        self.summary.issues.append(text)

    def save(self, marks, sent=(), items=()) -> None:
        if not self.dry_run:
            self.state.save(list(marks), list(sent), list(items))

    def run(self, quiet: timedelta, since: datetime | None) -> Summary:
        ready, self.summary.waiting = build_sittings(
            pieces(self.abs.listening_sessions(), self.state.marks(), since), self.now, quiet)

        skipped = [s for s in ready if s.skip]
        self.summary.skipped += len(skipped)
        self.save([m for s in skipped for m in marks_for(s)], [(s, None, None, s.skip) for s in skipped])

        by_item: dict[str, list[Sitting]] = {}
        for sitting in ready:
            if not sitting.skip:
                by_item.setdefault(sitting.item_id, []).append(sitting)
        for item_id, sittings in by_item.items():
            try:
                self.send_item(item_id, sittings)
            except HttpError as err:
                self.refused(err, sittings[-1].pieces[-1].session.title)

        self.finish_books()
        return self.summary

    def refused(self, err: HttpError, title: str) -> None:
        """A request Readwise refused for one book becomes an issue, so the other books still sync.
        A rejected token, a rate limit, a network or server error fails the whole check instead:
        nothing is sending, and the health check should show it."""
        if isinstance(err, AuthError) or err.status is None or not 400 <= err.status < 500 or err.status == 429:
            raise err
        self.issue(f'"{title}": Readwise refused a request ({err.code or err.status}, {err.method} {err.path}). '
                   "Trying again next check")

    # One book's sittings: find the book, set its length, skip overlaps, send the rest
    def send_item(self, item_id: str, sittings: list[Sitting]) -> None:
        meta = sittings[-1].pieces[-1].session
        item = self.state.item(item_id) or ItemState(item_id, None, None, False, False, False)
        found = self.resolve_book(meta, item)
        if found is None:
            return
        book, item = found
        if book is None:  # dry run, book would be added
            for sitting in sittings:
                self.would_send(meta.title, sitting)
            self.summary.sent += len(sittings)
            self.dry_sent[item_id] = (None, meta.title)
            return

        length = book.manual_total_seconds
        if length is None:
            length = round(meta.duration)
            if self.dry_run:
                self.log(f'would set length of "{meta.title}" to {length} s')
            else:
                code = self.rw.update_book(book.id, manual_total_seconds=length)
                if code:
                    self.issue(f'"{meta.title}": Readwise refused the audiobook length ({code}); a session may be '
                               "open in the Readwise app. Trying again next check")
                    self.save([], [], [item])
                    return
            item = dataclasses.replace(item, length_done=True)

        to_check = []
        for sitting in sittings:
            if sitting.seconds_at_end > length:
                if sitting.seconds_at_end > length + 1:
                    self.issue(f'"{meta.title}": a session ends at {sitting.seconds_at_end} s, but Readwise has the '
                               f"book as {length} s long. Check the length in Readwise (or the edition) and it "
                               "goes next check")
                    continue
                sitting = dataclasses.replace(sitting, seconds_at_end=length,
                                              seconds_at_start=min(sitting.seconds_at_start, length))
            to_check.append(sitting)

        to_send = self.drop_overlaps(book, meta, to_check)
        sent_any = False
        for start in range(0, len(to_send), MAX_BATCH):
            batch = to_send[start:start + MAX_BATCH]
            if self.dry_run:
                for sitting in batch:
                    self.would_send(meta.title, sitting)
                self.summary.sent += len(batch)
                self.dry_sent[item_id] = (book.id, meta.title)
                continue
            results = self.rw.add_sessions([payload(book.id, s, self.posts(s)) for s in batch])
            accepted = []
            for sitting, (session_id, code) in zip(batch, results):
                if session_id:
                    accepted.append((sitting, book.id, session_id, "sent"))
                else:
                    self.issue(f'"{meta.title}": Readwise refused the session {describe(sitting)} ({code}). '
                               "Trying again next check")
            self.save([m for s, *_ in accepted for m in marks_for(s)], accepted, [item])
            self.summary.sent += len(accepted)
            sent_any = sent_any or bool(accepted)

        if (sent_any or (self.dry_run and to_send)) and not item.start_moved:
            if self.status_now.get(book.id) in START_FROM:
                if self.dry_run:
                    self.log(f'would move "{meta.title}" to Currently reading')
                elif code := self.rw.update_book(book.id, status="currently_reading"):
                    self.issue(f'"{meta.title}": Readwise refused the move to Currently reading ({code})')
                    return
                self.status_now[book.id] = "currently_reading"
            item = dataclasses.replace(item, start_moved=True)
        self.save([], [], [item])

    def resolve_book(self, meta: AbsSession, item: ItemState):
        """(book, item) to send to; (None, item) when a dry run would add the book; None to skip."""
        books = self.library()
        linked = self.links.get(meta.item_id)
        if item.book_id is not None and linked in (None, item.book_id):
            if item.book_id in books:
                return books[item.book_id], item
            self.issue(f'"{meta.title}": Readwise book {item.book_id} is no longer in your library. Link another '
                       f'one in links.json: "{meta.item_id}": <Readwise book id>')
            return None

        book_id, matched_by, candidates = find_book(meta, list(books.values()), self.links)
        if candidates:
            listed = "; ".join(f"{b.title} — {b.author} (id {b.id})" for b in candidates)
            self.issue(f'"{meta.title}" matches more than one book in Readwise: {listed}. Pick one in links.json: '
                       f'"{meta.item_id}": <Readwise book id>')
            return None
        if book_id is not None:
            if book_id != item.book_id:  # a new book starts with nothing done
                item = ItemState(meta.item_id, book_id, matched_by, False, False, False)
            self.save([], [], [item])
            return books[book_id], item
        if meta.item_id in self.links:
            self.issue(f'"{meta.title}": links.json points to Readwise book {self.links[meta.item_id]}, which isn\'t '
                       "in your library")
            return None

        if self.dry_run:
            self.log(f'would add "{meta.title}" to Currently reading')
            return None, item
        book_id, result, code = self.rw.add_book(isbn=meta.isbn, asin=meta.asin, title=meta.title,
                                                 author=", ".join(meta.authors))
        if code:
            self.issue(f'"{meta.title}": Readwise couldn\'t add the book ({code})')
            return None
        if result == "existing" and book_id not in books:
            self._library = None  # added or restored since the library was read
            books = self.library()
        if result == "existing" and book_id in books:
            # Readwise matched a book already in the library: it keeps its shelf and length
            book = books[book_id]
        elif result == "existing":
            self.issue(f'"{meta.title}": Readwise matched it to book {book_id}, which isn\'t in your library')
            return None
        else:
            book = ReadwiseBook(book_id, meta.title, ", ".join(meta.authors), "want_to_read", None,
                                meta.isbn, meta.asin)
            books[book_id] = book
            self.status_now[book_id] = book.status
            self.log(f'added "{meta.title}" to Readwise')
        item = ItemState(meta.item_id, book_id, "added", False, False, False)
        self.save([], [], [item])
        return book, item

    def drop_overlaps(self, book: ReadwiseBook, meta: AbsSession, sittings: list[Sitting]) -> list[Sitting]:
        if not sittings:
            return []
        existing = [
            e for e in self.rw.sessions(book.id, min(s.started_at for s in sittings) - OVERLAP_WINDOW,
                                        max(s.ended_at for s in sittings) + OVERLAP_WINDOW)
            # No format: a Readwise app timer or Kindle session, which may be this same listening.
            # Under a minute (an accidental tap on the app's timer) can't be a copy: we never send
            # a sitting with less than MIN_LISTEN seconds of listening
            if e.format in ("audiobook", "") and not e.is_deleted
            and (e.ended_at - e.started_at).total_seconds() >= MIN_LISTEN
        ]
        keep, overlaps = [], []
        for sitting in sittings:
            if any(e.started_at < sitting.ended_at and e.ended_at > sitting.started_at for e in existing):
                overlaps.append(sitting)
                self.log(f'skipped "{meta.title}" {describe(sitting)}: Readwise already has it')
            else:
                keep.append(sitting)
        self.summary.skipped += len(overlaps)
        self.save([m for s in overlaps for m in marks_for(s)], [(s, book.id, None, "overlap") for s in overlaps])
        return keep

    # Books Audiobookshelf marks finished move to Finished, once. A dry run also checks the books
    # it would have sent to, so the first dry run shows these moves too.
    def finish_books(self) -> None:
        for item_id in sorted(self.state.sent_item_ids() | set(self.dry_sent)):
            try:
                self.finish_one(item_id)
            except HttpError as err:
                self.refused(err, self.dry_sent.get(item_id, (None, item_id))[1])

    def finish_one(self, item_id: str) -> None:
        item = self.state.item(item_id)
        if item is not None and item.finish_done:
            return
        book_id, title = self.dry_sent.get(item_id, (None, item_id))
        if item is not None and item.book_id is not None:
            book_id = item.book_id
        if book_id is None and item_id not in self.dry_sent:
            return
        progress = self.abs.progress(item_id)
        if progress is None or not progress.is_finished:
            return
        if book_id is None:  # dry run: the book would be added, on Want to read
            status = "want_to_read"
        else:
            book = self.library().get(book_id)
            if book is None:
                return
            status, title = self.status_now.get(book.id), book.title
        if status in FINISH_FROM:
            finished_at = progress.finished_at or self.now
            if self.dry_run:
                self.log(f'would move "{title}" to Finished ({finished_at:%Y-%m-%d})')
                return
            if code := self.rw.update_book(book_id, status="finished", finished_reading_at=finished_at):
                self.issue(f'"{title}": Readwise refused the move to Finished ({code})')
                return
            self.status_now[book_id] = "finished"
            self.log(f'moved "{title}" to Finished')
        if item is not None:
            self.save([], [], [dataclasses.replace(item, finish_done=True)])
