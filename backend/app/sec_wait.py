"""Durable SEC refusal window for a service directory, independent of selected tickers."""

import json
import os
from contextlib import ExitStack, contextmanager
from datetime import timedelta
from pathlib import Path
from tempfile import TemporaryDirectory

from filelock import FileLock

from .db import stamp, time_of
from .fed_feed import FeedError, retry_at

STOP = ("http_403", "http_429", "http_503")
MINUTES = 15


def read_wait(path):
    """Read the last atomic refusal record without taking the network lock."""
    try:
        raw_data = path.read_bytes()
    except FileNotFoundError:
        return None
    try:
        data = json.loads(raw_data)
        code = data["code"]
        raw = data["until"]
        if code not in STOP or not isinstance(raw, str):
            raise ValueError
        until = time_of(raw)
    except (KeyError, TypeError, ValueError, OverflowError) as exc:
        raise ValueError("invalid_sec_wait") from exc
    return code, until


class SecClient:
    """Serialize just the SEC request through response headers, never the other news feeds."""

    def __init__(self, client, home, *, clock=None, error=FeedError):
        self.client = client
        self.path = Path(home) / "sec-wait.json"
        self.clock = clock or time_of
        self.error = error
        self.requests = 0

    def waiting(self):
        # Fast path for an idle poller. The check under the lock remains authoritative.
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with FileLock(str(self.path) + ".lock", timeout=50):
            return self._read()

    def _read(self):
        entry = read_wait(self.path)
        return entry if entry and entry[1] > self.clock() else None

    def _save(self, code, until):
        with TemporaryDirectory(dir=self.path.parent) as folder:
            partial = Path(folder) / "wait"
            partial.write_text(json.dumps({"code": code, "until": stamp(until)}), encoding="utf-8")
            os.replace(partial, self.path)

    @contextmanager
    def stream(self, method, url, **options):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with ExitStack() as stack:
            # Check after acquiring the lock. Another process may just have received a refusal.
            with FileLock(str(self.path) + ".lock", timeout=50):
                pending = self._read()
                if pending:
                    raise self.error(*pending)
                self.requests += 1
                response = stack.enter_context(self.client.stream(method, url, **options))
                code = f"http_{response.status_code}"
                if code in STOP:
                    now = self.clock()
                    until = max(now + timedelta(minutes=MINUTES), retry_at(response, lambda: now) or now)
                    self._save(code, until)
                    raise self.error(code, until)
            yield response
