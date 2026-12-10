"""Settings from environment variables, and the optional links file."""

import json
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path


class ConfigError(Exception):
    """A setting is missing or wrong. The message lists every problem, one per line."""


@dataclass(frozen=True)
class Config:
    abs_url: str
    abs_api_key: str
    readwise_token: str
    poll: timedelta
    quiet: timedelta
    since: datetime | None
    data_dir: Path
    post_to_feed: bool = False

    @classmethod
    def from_env(cls, env: Mapping[str, str], *, keys_required: bool = True) -> "Config":
        """`keys_required=False` is for `health`, which reads only DATA_DIR and POLL_MINUTES."""
        problems: list[str] = []

        def required(name: str) -> str:
            value = env.get(name, "").strip()
            if not value and keys_required:
                problems.append(f"{name} is not set")
            return value

        def minutes(name: str, default: int) -> timedelta:
            raw = env.get(name, "").strip()
            if not raw:
                return timedelta(minutes=default)
            try:
                value = int(raw)
            except ValueError:
                value = 0
            if value < 1:
                problems.append(f"{name} must be a whole number of minutes, 1 or more (got {raw!r})")
                return timedelta(minutes=default)
            return timedelta(minutes=value)

        def secret(name: str) -> str:
            value = required(name)
            if keys_required and any(c.isspace() or not c.isprintable() for c in value):
                # Never repeat the value: it's a secret
                problems.append(f"{name} has a space or line break inside it; paste it again")
            return value

        abs_url = required("ABS_URL").rstrip("/")
        if keys_required and abs_url and not abs_url.lower().startswith(("http://", "https://")):
            problems.append(f"ABS_URL must start with http:// or https:// (got {abs_url!r})")
        abs_api_key = secret("ABS_API_KEY")
        readwise_token = secret("READWISE_TOKEN")
        poll = minutes("POLL_MINUTES", 15)
        quiet = minutes("QUIET_MINUTES", 30)

        since = None
        raw_since = env.get("IMPORT_SINCE", "").strip()
        if raw_since:
            try:
                since = datetime.fromisoformat(raw_since)
            except ValueError:
                problems.append(f"IMPORT_SINCE must be a date like 2026-10-01 (got {raw_since!r})")
            else:
                since = since.replace(tzinfo=UTC) if since.tzinfo is None else since.astimezone(UTC)

        raw_post = env.get("POST_TO_FEED", "").strip().lower()
        if raw_post not in ("", "true", "false", "1", "0", "yes", "no"):
            problems.append(f"POST_TO_FEED must be true or false (got {raw_post!r})")
        post_to_feed = raw_post in ("true", "1", "yes")

        if problems:
            raise ConfigError("\n".join(problems))
        return cls(
            abs_url=abs_url,
            abs_api_key=abs_api_key,
            readwise_token=readwise_token,
            poll=poll,
            quiet=quiet,
            since=since,
            data_dir=Path(env.get("DATA_DIR", "").strip() or "/data"),
            post_to_feed=post_to_feed,
        )


def load_links(path: Path) -> dict[str, int]:
    """Manual links from an Audiobookshelf item id to a Readwise book id. A missing file is no
    links."""
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text())
    except (OSError, ValueError) as err:
        raise ConfigError(f"{path.name}: can't read it as JSON ({err})") from None
    if not isinstance(data, dict) or not all(
        isinstance(k, str) and isinstance(v, int) and not isinstance(v, bool) for k, v in data.items()
    ):
        raise ConfigError(
            f'{path.name}: expected {{"<Audiobookshelf item id>": <Readwise book id>, ...}}'
        )
    return data
