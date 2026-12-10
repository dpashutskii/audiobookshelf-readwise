"""Command line: `run` checks every POLL_MINUTES, `once` checks once, `health` reports whether the
last good check is recent. `--dry-run` does one check that only logs what it would do.

Exit codes: 0 fine, 1 a check failed (`once`) or `health` is stale, 2 bad settings or a rejected key.
"""

import os
import signal
import sqlite3
import sys
import time
from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path

from . import __version__
from .audiobookshelf import AbsClient
from .config import Config, ConfigError, load_links
from .http import AuthError, Http, HttpError
from .readwise import ReadwiseClient
from .state import State
from .sync import run_check

USAGE = "usage: audiobookshelf-readwise [run|once|health] [--dry-run]"
READWISE_PATH = "/books/api/"


class _Stop(Exception):
    """Ends `main` with an exit code after the reason is logged."""

    def __init__(self, code: int):
        self.code = code


def _clients(config: Config):
    http = Http(f"audiobookshelf-readwise/{__version__}")
    return AbsClient(config.abs_url, config.abs_api_key, http), ReadwiseClient(config.readwise_token, http)


def _auth_message(err: AuthError) -> str:
    if READWISE_PATH in err.path:
        return "Readwise rejected the token (get one at https://readwise.io/access_token)"
    return "Audiobookshelf rejected the API key"


def _on_sigterm(signum, frame):
    raise KeyboardInterrupt


def main(argv: list[str] | None = None, environ: Mapping[str, str] = os.environ, *, sleep=time.sleep,
         now=lambda: datetime.now(UTC), make_clients=None) -> int:
    def log(message: str) -> None:
        for line in str(message).splitlines() or [""]:
            print(f"{now():%Y-%m-%d %H:%M:%S} {line}", flush=True)

    args = list(sys.argv[1:] if argv is None else argv)
    dry_run = "--dry-run" in args
    args = [a for a in args if a != "--dry-run"]
    command = args[0] if args else "run"
    if len(args) > 1 or command not in ("run", "once", "health"):
        log(USAGE)
        return 2

    try:
        config = Config.from_env(environ, keys_required=command != "health")
    except ConfigError as err:
        log(f"settings problem:\n{err}")
        return 2

    if command == "health":
        last_ok = config.data_dir / "last_ok"
        if not last_ok.exists():
            return 1
        return 0 if now().timestamp() - last_ok.stat().st_mtime <= 3 * config.poll.total_seconds() else 1

    if command == "run" and not dry_run:
        try:
            signal.signal(signal.SIGTERM, _on_sigterm)  # `docker stop` ends the loop cleanly
        except ValueError:
            pass  # not the main thread

    try:
        return _Runner(config, command, dry_run, sleep, now, log, make_clients or _clients).run()
    except _Stop as stop:
        return stop.code
    except KeyboardInterrupt:
        log("stopped")
        return 0


class _Runner:
    def __init__(self, config, command, dry_run, sleep, now, log, make_clients):
        self.config = config
        self.once = command == "once" or dry_run
        self.dry_run = dry_run
        self.sleep = sleep
        self.now = now
        self.log = log
        self.make_clients = make_clients
        self.last_issues: set[str] = set()

    def wait(self) -> None:
        self.sleep(self.config.poll.total_seconds())

    def run(self) -> int:
        self.log(f"audiobookshelf-readwise {__version__}" + (" (dry run: nothing is written)" if self.dry_run else ""))
        abs_client, readwise = self.make_clients(self.config)
        while not self.start(abs_client, readwise):
            if self.once:
                return 1
            self.wait()

        state_path = self.config.data_dir / "state.sqlite3"
        try:
            state = State(Path(":memory:") if self.dry_run and not state_path.exists() else state_path)
        except (OSError, sqlite3.Error) as err:
            self.log(f"can't open {state_path} ({err}). The data folder must be writable by uid 1000, "
                     "the user the container runs as")
            raise _Stop(2) from None
        while True:
            ok = self.check(abs_client, readwise, state)
            if self.once:
                return 0 if ok else 1
            self.wait()

    def start(self, abs_client, readwise) -> bool:
        try:
            self.log(f"Audiobookshelf: signed in as {abs_client.me()}")
            readwise.check()
            return True
        except AuthError as err:
            self.log(_auth_message(err))
            raise _Stop(2) from None
        except HttpError as err:
            self.log(f"can't start: {err}")
            return False

    def check(self, abs_client, readwise, state) -> bool:
        try:
            links = load_links(self.config.data_dir / "links.json")
        except ConfigError as err:
            # Running without the links could put listening on a book the user unlinked
            self.log(f"check skipped: {err}")
            return False
        try:
            summary = run_check(abs_client, readwise, state, links, now=self.now(), quiet=self.config.quiet,
                                since=self.config.since, dry_run=self.dry_run, log=self.log,
                                post_to_feed=self.config.post_to_feed)
        except AuthError as err:
            self.log(_auth_message(err))
            raise _Stop(2) from None
        except Exception as err:  # noqa: BLE001 - one bad check must not end the loop
            name = "" if isinstance(err, HttpError) else f"{type(err).__name__}: "
            self.log(f"check failed: {name}{err}")
            return False

        for issue in summary.issues:
            if issue not in self.last_issues:
                self.log(issue)
        self.last_issues = set(summary.issues)
        self.log(f"sent {summary.sent}, waiting {summary.waiting}, skipped {summary.skipped}, "
                 f"issues {len(summary.issues)}")
        if not self.dry_run:
            (self.config.data_dir / "last_ok").touch()
        return True


if __name__ == "__main__":
    sys.exit(main())
