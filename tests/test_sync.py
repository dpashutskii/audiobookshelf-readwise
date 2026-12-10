import dataclasses
from datetime import UTC, datetime, timedelta

import pytest

from abs_readwise.http import HttpError
from abs_readwise.models import AbsSession, Progress, ReadwiseBook, ReadwiseSession
from abs_readwise.state import State
from abs_readwise.sync import run_check
from fakes import FakeAbs, FakeReadwise

T = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)
QUIET = timedelta(minutes=30)


def listen(n, day=0, minutes=30, start_pos=None, item="li_a", title="Book A", listened=None, updated=None):
    """Session n: `minutes` of listening starting at 09:00 on day `day`."""
    start = T + timedelta(days=day)
    pos = start_pos if start_pos is not None else n * 3600
    secs = minutes * 60
    return AbsSession(
        id=f"s{n}", item_id=item, media_type="book", title=title, subtitle=None, authors=("Jane Doe",),
        isbn=None, asin=None, duration=36000.0, start_pos=pos, end_pos=pos + secs,
        listened=listened if listened is not None else secs,
        started_at=start, updated_at=updated or start + timedelta(minutes=minutes),
    )


def book(book_id=1, status="want_to_read", length=None, title="Book A", author="Jane Doe"):
    return ReadwiseBook(book_id, title, author, status, length, None, None)


class Run:
    def __init__(self, tmp_path, sessions, books=(), progress=None):
        self.abs = FakeAbs(sessions, progress)
        self.rw = FakeReadwise(books)
        self.state = State(tmp_path / "state.sqlite3")
        self.links = {}
        self.lines = []

    def check(self, now=None, dry_run=False, post=False):
        latest = max(s.updated_at for s in self.abs.sessions)
        return run_check(self.abs, self.rw, self.state, self.links, now=now or latest + timedelta(hours=1),
                         quiet=QUIET, since=None, dry_run=dry_run, log=self.lines.append, post_to_feed=post)


def test_first_run_sends_history_and_sets_length(tmp_path):
    run = Run(tmp_path, [listen(1, day=0), listen(2, day=1), listen(3, day=2)], [book()])
    summary = run.check()
    assert summary.sent == 3 and summary.issues == []
    assert run.rw.writes == [
        ("update_book", 1, {"manual_total_seconds": 36000}),
        ("add_sessions", 3),
        ("update_book", 1, {"status": "currently_reading"}),
    ]
    item = run.rw.items_sent[0]
    assert item == {
        "book_id": 1, "started_at": "2026-12-01T09:00:00Z", "ended_at": "2026-12-01T09:30:00Z",
        "format": "audiobook", "seconds_at_start": 3600, "seconds_at_end": 5400, "paused_seconds": 0,
        "publish_to_feed": False,
    }


def test_second_run_sends_nothing(tmp_path):
    run = Run(tmp_path, [listen(1)], [book()])
    run.check()
    assert run.check().sent == 0
    assert run.rw.add_sessions_calls == 1


def test_restart_after_partial_batch_sends_nothing_twice(tmp_path):
    run = Run(tmp_path, [listen(n, day=n, start_pos=n * 2000) for n in range(12)], [book(length=36000)])
    run.rw.fail_add_sessions_call = 2
    with pytest.raises(HttpError):
        run.check()
    assert len(run.rw.recorded) == 10
    run.rw.fail_add_sessions_call = None
    assert run.check().sent == 2
    assert len(run.rw.recorded) == 12
    assert len({s.started_at for s in run.rw.recorded}) == 12


def test_lost_state_skips_everything_already_in_readwise(tmp_path):
    grown = listen(1, day=0)
    run = Run(tmp_path, [grown, listen(2, day=1)], [book(length=36000)])
    run.check(now=T + timedelta(days=1, hours=2))
    # The first session grows later (resumed after the quiet time): only the new part is sent
    run.abs.sessions[0] = dataclasses.replace(
        grown, end_pos=grown.end_pos + 1800, listened=3600, updated_at=T + timedelta(hours=3))
    assert run.check(now=T + timedelta(days=1, hours=3)).sent == 1
    assert len(run.rw.recorded) == 3

    run.state = State(tmp_path / "lost.sqlite3")  # the state file is gone
    summary = run.check(now=T + timedelta(days=2))
    assert summary.sent == 0 and summary.skipped == 2
    assert len(run.rw.recorded) == 3


def test_partial_item_failure_marks_only_accepted(tmp_path):
    run = Run(tmp_path, [listen(1, day=0), listen(2, day=1), listen(3, day=2)], [book(length=36000)])
    run.rw.item_errors = {(1, 1): "invalid_value"}
    summary = run.check()
    assert summary.sent == 2
    assert any("invalid_value" in issue for issue in summary.issues)
    assert run.check().sent == 1
    assert run.rw.writes[-1] == ("add_sessions", 1)
    assert len(run.rw.recorded) == 3


def test_ebook_session_overlap_is_not_a_clash(tmp_path):
    run = Run(tmp_path, [listen(1)], [book(length=36000)])
    run.rw.recorded.append(ReadwiseSession(77, 1, T, T + timedelta(minutes=40), "ebook", False))
    assert run.check().sent == 1


def test_audiobook_overlap_is_skipped(tmp_path):
    run = Run(tmp_path, [listen(1)], [book(length=36000)])
    run.rw.recorded.append(ReadwiseSession(77, 1, T + timedelta(minutes=10), T + timedelta(minutes=50),
                                           "audiobook", False))
    summary = run.check()
    assert summary.sent == 0 and summary.skipped == 1
    assert run.check().skipped == 0  # handled: not looked at again


def test_missing_book_is_added_currently_reading(tmp_path):
    run = Run(tmp_path, [listen(1)], [])
    assert run.check().sent == 1
    [added] = run.rw.books.values()
    assert (added.status, added.manual_total_seconds) == ("currently_reading", 36000)
    assert run.rw.writes == [
        ("add_book", "Book A"),
        ("update_book", 1001, {"manual_total_seconds": 36000}),
        ("add_sessions", 1),
        ("update_book", 1001, {"status": "currently_reading"}),
    ]


def test_existing_result_keeps_length_and_shelf(tmp_path):
    run = Run(tmp_path, [listen(1)], [book(5, status="finished", length=50000, title="Different Title")])
    run.rw.existing_for_add = 5
    assert run.check().sent == 1
    assert [w for w in run.rw.writes if w[0] == "update_book"] == []
    assert (run.rw.books[5].status, run.rw.books[5].manual_total_seconds) == ("finished", 50000)
    assert run.rw.items_sent[0]["book_id"] == 5


def test_existing_result_on_want_to_read_moves_once(tmp_path):
    run = Run(tmp_path, [listen(1)], [book(5, status="want_to_read", length=36000, title="Different Title")])
    run.rw.existing_for_add = 5
    assert run.check().sent == 1
    assert [w for w in run.rw.writes if w[0] == "update_book"] == [
        ("update_book", 5, {"status": "currently_reading"})]


def test_one_refused_book_does_not_stop_the_others(tmp_path):
    a = listen(1, item="li_a", title="Book A")
    b = listen(2, item="li_b", title="Book B")
    run = Run(tmp_path, [a, b], [book(1, title="Book A"), book(2, title="Book B", length=36000)])
    run.rw.raise_on_update = {1: HttpError("PATCH", "/books/api/v1/books", 400, code="invalid_value")}
    summary = run.check()
    assert summary.sent == 1 and run.rw.items_sent[0]["book_id"] == 2
    assert any('"Book A"' in issue and "invalid_value" in issue for issue in summary.issues)


def test_readwise_down_still_fails_the_check(tmp_path):
    run = Run(tmp_path, [listen(1)], [book()])
    run.rw.raise_on_update = {1: HttpError("PATCH", "/books/api/v1/books", 503)}
    with pytest.raises(HttpError):
        run.check()


def test_session_without_format_counts_as_a_clash(tmp_path):
    # Sessions from the Readwise app's timer and from Kindle carry no format
    run = Run(tmp_path, [listen(1)], [book(length=36000)])
    run.rw.recorded.append(ReadwiseSession(77, 1, T, T + timedelta(minutes=30), "", False))
    summary = run.check()
    assert (summary.sent, summary.skipped) == (0, 1)


def test_first_dry_run_shows_the_move_to_finished(tmp_path):
    run = Run(tmp_path, [listen(1), listen(2, item="li_b", title="Book B")], [book()],
              progress={"li_a": Progress(True, T + timedelta(hours=5)), "li_b": Progress(True, None)})
    run.check(dry_run=True)
    text = "\n".join(run.lines)
    assert 'would move "Book A" to Finished (2026-12-01)' in text
    assert 'would move "Book B" to Finished' in text
    assert run.rw.writes == []


def test_link_replaces_stored_book_that_is_gone(tmp_path):
    run = Run(tmp_path, [listen(1, day=0)], [book(1, length=36000)])
    run.check()
    del run.rw.books[1]
    run.rw.books[2] = book(2, status="currently_reading", length=36000, title="Other")
    run.abs.sessions.append(listen(2, day=1))
    assert run.check().sent == 0  # stored book is gone: reported, not sent
    run.links = {"li_a": 2}
    assert run.check().sent == 1
    assert run.rw.items_sent[-1]["book_id"] == 2


def test_ambiguous_book_reported_not_sent(tmp_path):
    run = Run(tmp_path, [listen(1)], [book(1), book(2)])
    summary = run.check()
    assert summary.sent == 0
    [issue] = summary.issues
    assert "id 1" in issue and "id 2" in issue and "links.json" in issue and "li_a" in issue
    assert run.rw.writes == []


def test_link_resolves_ambiguity(tmp_path):
    run = Run(tmp_path, [listen(1)], [book(1), book(2)])
    run.links = {"li_a": 2}
    assert run.check().sent == 1
    assert run.rw.items_sent[0]["book_id"] == 2


def test_length_refused_retries_next_check(tmp_path):
    run = Run(tmp_path, [listen(1)], [book()])
    run.rw.refuse_length = {1}
    summary = run.check()
    assert summary.sent == 0
    assert any("open in the Readwise app" in issue for issue in summary.issues)
    run.rw.refuse_length = set()
    assert run.check().sent == 1
    assert run.rw.books[1].manual_total_seconds == 36000


def test_position_past_length(tmp_path):
    clipped = listen(1, day=0, start_pos=0, minutes=30)  # ends at 1800 s
    held = listen(2, day=1, start_pos=30, minutes=30)  # ends at 1830 s
    run = Run(tmp_path, [clipped, held], [book(length=1799)])
    summary = run.check()
    assert summary.sent == 1
    assert run.rw.items_sent[0]["seconds_at_end"] == 1799
    [issue] = summary.issues
    assert "1830" in issue and "1799" in issue


def test_want_to_read_moves_once(tmp_path):
    run = Run(tmp_path, [listen(1, day=0)], [book(status="want_to_read", length=36000)])
    run.check()
    assert run.rw.books[1].status == "currently_reading"
    run.rw.books[1] = dataclasses.replace(run.rw.books[1], status="paused")
    run.abs.sessions.append(listen(2, day=1))
    assert run.check().sent == 1
    assert run.rw.books[1].status == "paused"


def test_finish_moves_to_finished_with_date(tmp_path):
    finished = T + timedelta(hours=5)
    run = Run(tmp_path, [listen(1)], [book(status="currently_reading", length=36000)],
              progress={"li_a": Progress(True, finished)})
    run.check()
    assert run.rw.books[1].status == "finished"
    assert run.rw.finished_dates[1] == finished
    writes = len(run.rw.writes)
    run.check()
    assert len(run.rw.writes) == writes


def test_not_finished_stays(tmp_path):
    run = Run(tmp_path, [listen(1)], [book(status="currently_reading", length=36000)],
              progress={"li_a": Progress(False, None)})
    run.check()
    assert run.rw.books[1].status == "currently_reading"


def test_finished_book_never_touched(tmp_path):
    run = Run(tmp_path, [listen(1)], [book(status="finished", length=36000)],
              progress={"li_a": Progress(True, T + timedelta(hours=5))})
    assert run.check().sent == 1
    assert [w for w in run.rw.writes if w[0] == "update_book"] == []


def test_paused_book_not_finished(tmp_path):
    run = Run(tmp_path, [listen(1)], [book(status="paused", length=36000)],
              progress={"li_a": Progress(True, T + timedelta(hours=5))})
    run.check()
    assert run.rw.books[1].status == "paused"


def test_dry_run_changes_nothing(tmp_path):
    run = Run(tmp_path, [listen(1), listen(2, item="li_b", title="Book B")], [book()])
    summary = run.check(dry_run=True)
    assert run.rw.writes == []
    assert run.state.marks() == {} and run.state.items() == []
    text = "\n".join(run.lines)
    assert "would send" in text and 'would add "Book B"' in text and "would set length" in text
    assert summary.sent == 2


def test_short_sessions_are_skipped_and_handled(tmp_path):
    run = Run(tmp_path, [listen(1, minutes=0, listened=30, updated=T + timedelta(seconds=40))], [book()])
    summary = run.check()
    assert summary.sent == 0 and summary.skipped == 1
    assert run.rw.writes == []
    assert run.check().skipped == 0


def test_waiting_counted(tmp_path):
    run = Run(tmp_path, [listen(1)], [book()])
    summary = run.check(now=T + timedelta(minutes=40))
    assert (summary.sent, summary.waiting) == (0, 1)
    assert run.rw.writes == []


def test_empty_or_under_a_minute_app_session_does_not_block(tmp_path):
    # An accidental tap on the Readwise app's timer leaves a 0-second session. We never send a
    # sitting under a minute, so a session that short can't be a copy of one.
    run = Run(tmp_path, [listen(1)], [book(length=36000)])
    run.rw.recorded.append(ReadwiseSession(77, 1, T + timedelta(minutes=10), T + timedelta(minutes=10), "", False))
    run.rw.recorded.append(ReadwiseSession(78, 1, T + timedelta(minutes=20), T + timedelta(minutes=20, seconds=45),
                                           "", False))
    summary = run.check()
    assert (summary.sent, summary.skipped) == (1, 0)


def test_post_to_feed_posts_only_sittings_from_the_last_day(tmp_path):
    # Older sittings (a first run's history, a catch-up after downtime) go in without a post
    run = Run(tmp_path, [listen(1, day=0), listen(2, day=3)], [book(length=36000)])
    run.check(post=True)
    assert [i["publish_to_feed"] for i in run.rw.items_sent] == [False, True]


def test_dry_run_says_which_sittings_would_be_posted(tmp_path):
    run = Run(tmp_path, [listen(1, day=0), listen(2, day=3)], [book(length=36000)])
    run.check(post=True, dry_run=True)
    sends = [line for line in run.lines if line.startswith("would send")]
    assert [line.endswith(", and post it") for line in sends] == [False, True]
