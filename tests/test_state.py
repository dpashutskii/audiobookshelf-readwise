from datetime import UTC, datetime, timedelta

import pytest

from abs_readwise.models import AbsSession, ItemState, Mark, Piece, Sitting
from abs_readwise.state import State

T = datetime(2026, 12, 8, 9, 30, tzinfo=UTC)


def sitting(item="li_a"):
    session = AbsSession("s1", item, "book", "Book A", None, ("Jane Doe",), None, None,
                         36000.0, 100.0, 1900.0, 1750.0, T, T + timedelta(minutes=30))
    return Sitting(item, (Piece(session, T, 100.0, 1750.0),), T, T + timedelta(minutes=30),
                   100, 1900, 1750.0, 50, None)


def test_empty_state(tmp_path):
    state = State(tmp_path / "state.sqlite3")
    assert state.marks() == {}
    assert state.items() == []
    assert state.item("li_a") is None
    assert state.sent_item_ids() == set()


def test_roundtrip_marks_items_sittings(tmp_path):
    path = tmp_path / "state.sqlite3"
    mark = Mark("s1", "li_a", 1900.0, 1750.0, T + timedelta(minutes=30))
    item = ItemState("li_a", 42, "title", True, True, False)
    State(path).save([mark], [(sitting(), 42, 900, "sent")], [item])

    state = State(path)  # reopened
    assert state.marks() == {"s1": mark}
    assert state.item("li_a") == item
    assert state.items() == [item]
    assert state.sent_item_ids() == {"li_a"}


def test_items_are_replaced(tmp_path):
    state = State(tmp_path / "state.sqlite3")
    state.save([], [], [ItemState("li_a", 42, "title", False, False, False)])
    state.save([], [], [ItemState("li_a", 42, "title", True, True, True)])
    assert state.item("li_a") == ItemState("li_a", 42, "title", True, True, True)


def test_marks_are_replaced(tmp_path):
    state = State(tmp_path / "state.sqlite3")
    state.save([Mark("s1", "li_a", 10.0, 5.0, T)])
    state.save([Mark("s1", "li_a", 20.0, 15.0, T + timedelta(hours=1))])
    assert state.marks()["s1"].end_pos == 20.0


def test_skips_do_not_count_as_sent(tmp_path):
    state = State(tmp_path / "state.sqlite3")
    state.save([], [(sitting("li_a"), 42, None, "overlap"), (sitting("li_b"), None, None, "short")])
    assert state.sent_item_ids() == set()


def test_save_is_atomic(tmp_path):
    state = State(tmp_path / "state.sqlite3")
    with pytest.raises(Exception):
        state.save([Mark("s1", "li_a", 1.0, 1.0, T)], [(sitting(), object(), None, "sent")])
    assert state.marks() == {}

