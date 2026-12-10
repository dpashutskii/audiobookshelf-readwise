from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from abs_readwise.config import Config, ConfigError, load_links

REQUIRED = {
    "ABS_URL": "https://abs.example.com/",
    "ABS_API_KEY": "abs-key",
    "READWISE_TOKEN": "rw-token",
}


def test_minimal_env():
    config = Config.from_env(REQUIRED)
    assert config.abs_url == "https://abs.example.com"
    assert config.abs_api_key == "abs-key"
    assert config.readwise_token == "rw-token"
    assert config.poll == timedelta(minutes=15)
    assert config.quiet == timedelta(minutes=30)
    assert config.since is None
    assert config.data_dir == Path("/data")


def test_missing_required_listed_together():
    with pytest.raises(ConfigError) as err:
        Config.from_env({})
    message = str(err.value)
    for name in ("ABS_URL", "ABS_API_KEY", "READWISE_TOKEN"):
        assert name in message


def test_blank_required_counts_as_missing():
    with pytest.raises(ConfigError) as err:
        Config.from_env({**REQUIRED, "READWISE_TOKEN": "  "})
    assert "READWISE_TOKEN" in str(err.value)


def test_bad_numbers():
    with pytest.raises(ConfigError) as err:
        Config.from_env({**REQUIRED, "POLL_MINUTES": "x"})
    assert "POLL_MINUTES" in str(err.value)
    with pytest.raises(ConfigError) as err:
        Config.from_env({**REQUIRED, "QUIET_MINUTES": "0"})
    assert "QUIET_MINUTES" in str(err.value)


def test_numbers_override():
    config = Config.from_env({**REQUIRED, "POLL_MINUTES": "5", "QUIET_MINUTES": "45"})
    assert config.poll == timedelta(minutes=5)
    assert config.quiet == timedelta(minutes=45)


def test_import_since_date_and_datetime():
    config = Config.from_env({**REQUIRED, "IMPORT_SINCE": "2026-10-01"})
    assert config.since == datetime(2026, 10, 1, tzinfo=UTC)
    config = Config.from_env({**REQUIRED, "IMPORT_SINCE": "2026-10-01T12:00:00+02:00"})
    assert config.since == datetime(2026, 10, 1, 10, 0, tzinfo=UTC)
    with pytest.raises(ConfigError) as err:
        Config.from_env({**REQUIRED, "IMPORT_SINCE": "last week"})
    assert "IMPORT_SINCE" in str(err.value)


def test_data_dir_override():
    config = Config.from_env({**REQUIRED, "DATA_DIR": "/tmp/x"})
    assert config.data_dir == Path("/tmp/x")


def test_links_file(tmp_path):
    path = tmp_path / "links.json"
    assert load_links(path) == {}
    path.write_text('{"li_1": 123}')
    assert load_links(path) == {"li_1": 123}
    path.write_text('{"li_1": "x"}')
    with pytest.raises(ConfigError) as err:
        load_links(path)
    assert "links.json" in str(err.value)
    path.write_text("{not json")
    with pytest.raises(ConfigError) as err:
        load_links(path)
    assert "links.json" in str(err.value)


def test_token_with_line_break_or_space_is_refused_without_showing_it():
    for bad in ("abc\ndef", "abc def"):
        with pytest.raises(ConfigError) as caught:
            Config.from_env({**REQUIRED, "READWISE_TOKEN": bad, "ABS_API_KEY": bad})
        message = str(caught.value)
        assert "READWISE_TOKEN" in message and "ABS_API_KEY" in message
        assert "abc" not in message


def test_abs_url_needs_http_or_https():
    with pytest.raises(ConfigError) as caught:
        Config.from_env({**REQUIRED, "ABS_URL": "abs.example.com"})
    assert "ABS_URL" in str(caught.value) and "http" in str(caught.value)


def test_post_to_feed_is_off_unless_turned_on():
    assert Config.from_env(REQUIRED).post_to_feed is False
    assert Config.from_env({**REQUIRED, "POST_TO_FEED": "true"}).post_to_feed is True
    assert Config.from_env({**REQUIRED, "POST_TO_FEED": "False"}).post_to_feed is False
    with pytest.raises(ConfigError) as err:
        Config.from_env({**REQUIRED, "POST_TO_FEED": "maybe"})
    assert "POST_TO_FEED" in str(err.value)
