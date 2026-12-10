import os
from datetime import UTC, datetime, timedelta

from abs_readwise import __version__
from abs_readwise.cli import main
from abs_readwise.http import AuthError, HttpError
from abs_readwise.models import AbsSession, ReadwiseBook
from fakes import FakeAbs, FakeReadwise

NOW = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)


def env(tmp_path, **extra):
    return {"ABS_URL": "http://abs.example", "ABS_API_KEY": "abs-key", "READWISE_TOKEN": "rw-token",
            "DATA_DIR": str(tmp_path), **extra}


def session(n=1, title="Book A"):
    start = NOW - timedelta(hours=3) + timedelta(minutes=n)
    return AbsSession(f"s{n}", "li_a", "book", title, None, ("Jane Doe",), None, None, 36000.0,
                      0.0, 1800.0, 1800.0, start, start + timedelta(minutes=30))


def book(book_id=1):
    return ReadwiseBook(book_id, "Book A", "Jane Doe", "currently_reading", 36000, None, None)


def clients(abs_client, readwise):
    return lambda config: (abs_client, readwise)


def stop_after(checks):
    calls = []

    def sleep(seconds):
        calls.append(seconds)
        if len(calls) >= checks:
            raise KeyboardInterrupt

    return sleep, calls


def test_once_runs_one_check_and_touches_last_ok(tmp_path, capsys):
    rw = FakeReadwise([book()])
    code = main(["once"], env(tmp_path), now=lambda: NOW, make_clients=clients(FakeAbs([session()]), rw))
    out = capsys.readouterr().out
    assert code == 0
    assert (tmp_path / "last_ok").exists()
    assert len(rw.recorded) == 1
    assert f"audiobookshelf-readwise {__version__}" in out
    assert "Audiobookshelf: signed in as reader" in out
    assert "sent 1, waiting 0, skipped 0, issues 0" in out
    assert out.splitlines()[0].startswith("2026-12-01 12:00:00 ")
    assert "rw-token" not in out and "abs-key" not in out


def test_dry_run_does_not_touch_last_ok(tmp_path, capsys):
    rw = FakeReadwise([book()])
    code = main(["run", "--dry-run"], env(tmp_path), now=lambda: NOW,
                make_clients=clients(FakeAbs([session()]), rw), sleep=lambda s: 1 / 0)
    out = capsys.readouterr().out
    assert code == 0
    assert not (tmp_path / "last_ok").exists()
    assert not (tmp_path / "state.sqlite3").exists()
    assert rw.writes == []
    assert "would send" in out


def test_bad_readwise_token_exits_2_with_hint(tmp_path, capsys):
    class Refusing(FakeReadwise):
        def check(self):
            raise AuthError("GET", "/books/api/v1/books", 401)

    code = main(["run"], env(tmp_path), now=lambda: NOW, make_clients=clients(FakeAbs(), Refusing()))
    out = capsys.readouterr().out
    assert code == 2
    assert "Readwise rejected the token (get one at https://readwise.io/access_token)" in out


def test_bad_audiobookshelf_key_exits_2(tmp_path, capsys):
    class Refusing(FakeAbs):
        def me(self):
            raise AuthError("GET", "/api/me", 401)

    code = main(["once"], env(tmp_path), now=lambda: NOW, make_clients=clients(Refusing(), FakeReadwise()))
    assert code == 2
    assert "Audiobookshelf rejected the API key" in capsys.readouterr().out


def test_config_error_exits_2_and_lists_problems(tmp_path, capsys):
    code = main(["once"], {"POLL_MINUTES": "0"}, now=lambda: NOW, make_clients=lambda c: 1 / 0)
    out = capsys.readouterr().out
    assert code == 2
    for problem in ("ABS_URL is not set", "ABS_API_KEY is not set", "READWISE_TOKEN is not set", "POLL_MINUTES"):
        assert problem in out


def test_unknown_command_exits_2(tmp_path, capsys):
    assert main(["sync"], env(tmp_path), now=lambda: NOW, make_clients=lambda c: 1 / 0) == 2


def test_run_survives_network_error(tmp_path, capsys):
    class Flaky(FakeAbs):
        calls = 0

        def listening_sessions(self):
            self.calls += 1
            if self.calls == 1:
                raise HttpError("GET", "/api/me/listening-sessions", None, reason="connection refused")
            return super().listening_sessions()

    abs_client = Flaky([session()])
    sleep, calls = stop_after(2)
    code = main(["run"], env(tmp_path, POLL_MINUTES="15"), now=lambda: NOW, sleep=sleep,
                make_clients=clients(abs_client, FakeReadwise([book()])))
    out = capsys.readouterr().out
    assert code == 0
    assert abs_client.calls == 2
    assert calls == [900, 900]
    assert "connection refused" in out
    assert "sent 1" in out


def test_once_failed_check_exits_1(tmp_path, capsys):
    class Down(FakeAbs):
        def listening_sessions(self):
            raise HttpError("GET", "/api/me/listening-sessions", 502)

    assert main(["once"], env(tmp_path), now=lambda: NOW, make_clients=clients(Down(), FakeReadwise())) == 1
    assert not (tmp_path / "last_ok").exists()


def test_issue_logged_only_when_new(tmp_path, capsys):
    sleep, _ = stop_after(2)
    rw = FakeReadwise([book(1), book(2)])  # two books match: an issue every check
    main(["run"], env(tmp_path), now=lambda: NOW, sleep=sleep, make_clients=clients(FakeAbs([session()]), rw))
    out = capsys.readouterr().out
    assert out.count("matches more than one book") == 1
    assert out.count("issues 1") == 2


def test_links_reloaded_each_check(tmp_path, capsys):
    rw = FakeReadwise([book(1), book(2)])
    abs_client = FakeAbs([session()])
    main(["once"], env(tmp_path), now=lambda: NOW, make_clients=clients(abs_client, rw))
    (tmp_path / "links.json").write_text('{"li_a": 2}')
    main(["once"], env(tmp_path), now=lambda: NOW, make_clients=clients(abs_client, rw))
    assert [s.book_id for s in rw.recorded] == [2]


def test_broken_links_file_skips_the_check(tmp_path, capsys):
    (tmp_path / "links.json").write_text("{not json")
    rw = FakeReadwise([book()])
    code = main(["once"], env(tmp_path), now=lambda: NOW, make_clients=clients(FakeAbs([session()]), rw))
    assert code == 1
    assert rw.writes == []
    assert "links.json" in capsys.readouterr().out


def test_health_needs_no_keys(tmp_path):
    (tmp_path / "last_ok").touch()
    os.utime(tmp_path / "last_ok", (NOW.timestamp(),) * 2)
    assert main(["health"], {"DATA_DIR": str(tmp_path)}, now=lambda: NOW) == 0
    assert main(["health"], {"DATA_DIR": str(tmp_path / "missing")}, now=lambda: NOW) == 1


def test_health_fresh_and_stale(tmp_path):
    e = env(tmp_path, POLL_MINUTES="15")
    assert main(["health"], e, now=lambda: NOW) == 1  # never checked
    last_ok = tmp_path / "last_ok"
    last_ok.touch()
    os.utime(last_ok, ((NOW - timedelta(minutes=44)).timestamp(),) * 2)
    assert main(["health"], e, now=lambda: NOW) == 0
    os.utime(last_ok, ((NOW - timedelta(minutes=46)).timestamp(),) * 2)
    assert main(["health"], e, now=lambda: NOW) == 1


def test_unusable_data_folder_exits_2_with_a_plain_message(tmp_path, capsys):
    blocker = tmp_path / "not-a-folder"
    blocker.write_text("")
    code = main(["once"], env(tmp_path, DATA_DIR=str(blocker / "data")), now=lambda: NOW,
                make_clients=clients(FakeAbs([session()]), FakeReadwise([book()])))
    out = capsys.readouterr().out
    assert code == 2
    assert "uid 1000" in out and "Traceback" not in out


def test_tokens_never_reach_the_output_or_state(tmp_path, capsys):
    # The real HTTP client, against a port where nothing listens
    e = env(tmp_path, ABS_URL="http://127.0.0.1:9", ABS_API_KEY="SENTINEL-ABS", READWISE_TOKEN="SENTINEL-RW")
    assert main(["once"], e, now=lambda: NOW) == 1
    assert main(["once"], {**e, "READWISE_TOKEN": "SENTINEL\nRW"}, now=lambda: NOW) == 2
    out = capsys.readouterr().out
    assert "SENTINEL" not in out
    for path in tmp_path.rglob("*"):
        if path.is_file():
            assert b"SENTINEL" not in path.read_bytes()


def test_post_to_feed_setting_reaches_the_sessions(tmp_path):
    rw = FakeReadwise([book()])
    main(["once"], env(tmp_path, POST_TO_FEED="true"), now=lambda: NOW,
         make_clients=clients(FakeAbs([session()]), rw))
    assert rw.items_sent[0]["publish_to_feed"] is True
