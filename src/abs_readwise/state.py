"""What the sync has done, in one SQLite file: how far each Audiobookshelf session is handled
(marks), every sitting it sent or skipped, and what it knows per book. No tokens are stored."""

import json
import sqlite3
from datetime import UTC, datetime
from pathlib import Path

from .models import ItemState, Mark, Sitting

SCHEMA = """
create table if not exists marks (
  session_id text primary key, item_id text not null, end_pos real not null,
  listened real not null, updated_at text not null);
create table if not exists sittings (
  id integer primary key, item_id text not null, book_id integer, started_at text not null,
  ended_at text not null, seconds_at_start integer not null, seconds_at_end integer not null,
  readwise_session_id integer, outcome text not null, session_ids_json text not null,
  recorded_at text not null);
create table if not exists items (
  item_id text primary key, book_id integer, matched_by text, length_done integer not null,
  start_moved integer not null, finish_done integer not null);
create table if not exists meta (key text primary key, value text not null);
insert or ignore into meta values ('schema_version', '1');
"""


def _iso(moment: datetime) -> str:
    return moment.astimezone(UTC).isoformat()


class State:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path)
        self.db.executescript(SCHEMA)

    def marks(self) -> dict[str, Mark]:
        rows = self.db.execute("select session_id, item_id, end_pos, listened, updated_at from marks")
        return {r[0]: Mark(r[0], r[1], r[2], r[3], datetime.fromisoformat(r[4])) for r in rows}

    def save(self, marks: list[Mark], sent: list[tuple[Sitting, int | None, int | None, str]] = (),
             items: list[ItemState] = ()) -> None:
        now = _iso(datetime.now(UTC))
        with self.db:  # one transaction: all or nothing
            self.db.executemany(
                "insert or replace into marks values (?, ?, ?, ?, ?)",
                [(m.session_id, m.item_id, m.end_pos, m.listened, _iso(m.updated_at)) for m in marks],
            )
            self.db.executemany(
                "insert into sittings (item_id, book_id, started_at, ended_at, seconds_at_start,"
                " seconds_at_end, readwise_session_id, outcome, session_ids_json, recorded_at)"
                " values (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                [
                    (s.item_id, book_id, _iso(s.started_at), _iso(s.ended_at), s.seconds_at_start,
                     s.seconds_at_end, session_id, outcome, json.dumps([p.session.id for p in s.pieces]), now)
                    for s, book_id, session_id, outcome in sent
                ],
            )
            self.db.executemany(
                "insert or replace into items values (?, ?, ?, ?, ?, ?)",
                [(i.item_id, i.book_id, i.matched_by, i.length_done, i.start_moved, i.finish_done) for i in items],
            )

    def item(self, item_id: str) -> ItemState | None:
        row = self.db.execute("select * from items where item_id = ?", (item_id,)).fetchone()
        return _item(row) if row else None

    def items(self) -> list[ItemState]:
        return [_item(r) for r in self.db.execute("select * from items order by item_id")]

    def sent_item_ids(self) -> set[str]:
        return {r[0] for r in self.db.execute("select distinct item_id from sittings where outcome = 'sent'")}


def _item(row) -> ItemState:
    return ItemState(row[0], row[1], row[2], bool(row[3]), bool(row[4]), bool(row[5]))
