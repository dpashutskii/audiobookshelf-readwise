from datetime import UTC, datetime, timedelta

from abs_readwise.models import AbsSession, Mark
from abs_readwise.sittings import build_sittings, pieces

QUIET = timedelta(minutes=30)
DAY = datetime(2026, 11, 17, tzinfo=UTC)


def at(hhmm: str, day: datetime = DAY) -> datetime:
    h, m = map(int, hhmm.split(":"))
    return day + timedelta(hours=h, minutes=m)


def session(sid, start, end, start_pos, end_pos, listened, item="li_a", media_type="book"):
    return AbsSession(
        id=sid, item_id=item, media_type=media_type, title="Book A", subtitle=None,
        authors=("Jane Doe",), isbn=None, asin=None, duration=36000.0,
        start_pos=start_pos, end_pos=end_pos, listened=listened, started_at=start, updated_at=end,
    )


def sittings_of(sessions, now=None, marks=None, since=None):
    now = now or max(s.updated_at for s in sessions) + timedelta(hours=1)
    return build_sittings(pieces(sessions, marks or {}, since), now, QUIET)


def test_long_sitting_stays_one():
    start = at("14:00")
    ready, waiting = sittings_of([session("s1", start, start + timedelta(minutes=120), 1000, 8020, 117 * 60)])
    assert waiting == 0
    [sitting] = ready
    assert (sitting.seconds_at_start, sitting.seconds_at_end) == (1000, 8020)
    assert sitting.paused_seconds == 180
    assert sitting.skip is None
    assert (sitting.started_at, sitting.ended_at) == (start, start + timedelta(minutes=120))


def test_split_under_5_minutes_joins():
    ready, _ = sittings_of([
        session("s1", at("08:00"), at("08:50"), 10000, 12900, 2880),
        session("s2", at("08:52"), at("09:10"), 12900, 13980, 1050),
    ])
    [sitting] = ready
    assert (sitting.started_at, sitting.ended_at) == (at("08:00"), at("09:10"))
    assert (sitting.seconds_at_start, sitting.seconds_at_end) == (10000, 13980)
    assert sitting.listened == 3930
    assert sitting.paused_seconds == 70 * 60 - 3930
    assert [p.session.id for p in sitting.pieces] == ["s1", "s2"]


def test_gap_of_11_minutes_stays_apart():
    ready, _ = sittings_of([
        session("s1", at("08:00"), at("08:50"), 10000, 12900, 2880),
        session("s2", at("09:01"), at("09:19"), 12900, 13980, 1050),
    ])
    assert len(ready) == 2


def test_other_books_never_join():
    ready, _ = sittings_of([
        session("s1", at("09:15"), at("10:05"), 100, 3000, 2800, item="li_a"),
        session("s2", at("10:06"), at("10:20"), 100, 1000, 900, item="li_b"),
    ])
    assert sorted(s.item_id for s in ready) == ["li_a", "li_b"]


def test_recent_session_waits():
    end = at("10:05")
    ready, waiting = sittings_of([session("s1", at("09:15"), end, 100, 3000, 2800)], now=end + timedelta(minutes=10))
    assert ready == [] and waiting == 1

    now = at("12:00")
    ready, waiting = sittings_of([
        session("s1", now - timedelta(minutes=70), now - timedelta(minutes=40), 100, 1900, 1790),
        session("s2", now - timedelta(minutes=38), now - timedelta(minutes=10), 1900, 3500, 1600),
    ], now=now)
    assert ready == [] and waiting == 2


def test_quiet_boundary_is_ready():
    end = at("10:05")
    ready, waiting = sittings_of([session("s1", at("09:15"), end, 100, 3000, 2800)], now=end + QUIET)
    assert len(ready) == 1 and waiting == 0


def test_short_sitting_skipped():
    [sitting], _ = sittings_of([session("s1", at("18:40"), at("18:41"), 700, 730, 30)])
    assert sitting.skip == "short"


def test_paused_open_session():
    start = at("13:20")
    [sitting], _ = sittings_of([session("s1", start, start + timedelta(minutes=160), 5000, 8100, 3060)])
    assert (sitting.seconds_at_start, sitting.seconds_at_end) == (5000, 8100)
    assert sitting.paused_seconds == 160 * 60 - 3060
    assert sitting.skip is None


def test_paused_for_hours_with_no_listening_is_short():
    start = at("15:45")
    [sitting], _ = sittings_of([session("s1", start, start + timedelta(minutes=380), 15000, 14950, 25)])
    assert sitting.skip == "short"


def test_jump_uses_listened():
    [sitting], _ = sittings_of([session("s1", at("07:40"), at("08:00"), 0, 15500, 95)])
    assert (sitting.seconds_at_start, sitting.seconds_at_end) == (15405, 15500)


def test_rewind_uses_listened():
    [sitting], _ = sittings_of([session("s1", at("10:40"), at("10:55"), 21000, 20700, 870)])
    assert (sitting.seconds_at_start, sitting.seconds_at_end) == (19830, 20700)


def test_listened_fallback_never_goes_below_zero():
    [sitting], _ = sittings_of([session("s1", at("11:00"), at("11:30"), 3000, 50, 600)])
    assert (sitting.seconds_at_start, sitting.seconds_at_end) == (0, 50)


def test_grown_session_sends_only_new_part():
    t = at("12:00")
    grown = session("s1", t - timedelta(minutes=15), t + timedelta(hours=2), 100, 2800, 2700)
    mark = Mark("s1", "li_a", end_pos=1000, listened=900, updated_at=t)
    [piece] = pieces([grown], {"s1": mark}, None)
    assert (piece.started_at, piece.start_pos, piece.listened) == (t, 1000, 1800)
    [sitting], _ = build_sittings([piece], t + timedelta(hours=3), QUIET)
    assert (sitting.started_at, sitting.ended_at) == (t, t + timedelta(hours=2))
    assert (sitting.seconds_at_start, sitting.seconds_at_end) == (1000, 2800)


def test_unchanged_marked_session_gives_nothing():
    s = session("s1", at("09:15"), at("10:05"), 100, 3000, 2800)
    mark = Mark("s1", "li_a", end_pos=3000, listened=2800, updated_at=at("10:05"))
    assert pieces([s], {"s1": mark}, None) == []


def test_marked_session_updated_without_listening_gives_nothing():
    s = session("s1", at("09:15"), at("11:00"), 100, 3000, 2800)
    mark = Mark("s1", "li_a", end_pos=3000, listened=2800, updated_at=at("10:05"))
    assert pieces([s], {"s1": mark}, None) == []


def test_podcasts_and_since_filtered():
    sessions = [
        session("pod", at("09:00"), at("09:15"), 0, 1800, 1800, media_type="podcast"),
        session("old", at("08:00", DAY - timedelta(days=40)), at("08:30", DAY - timedelta(days=40)), 0, 1800, 1800),
        session("new", at("10:00"), at("10:30"), 0, 1800, 1800),
    ]
    assert [p.session.id for p in pieces(sessions, {}, DAY - timedelta(days=1))] == ["new"]


def test_over_24h_skipped():
    start = at("09:00")
    [sitting], _ = sittings_of([session("s1", start, start + timedelta(hours=25), 0, 3600, 3600)])
    assert sitting.skip == "too_long"
