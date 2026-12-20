"""Claude apps the service closed while blocked, kept until their owner reopens them."""

from __future__ import annotations

import json
import os
import threading
import time


class ClosedSessions:
    MAX_AGE = 7 * 24 * 3600
    # A shell asks right after its session was closed; older records belong to tabs that are gone.
    CLAIM_MAX_AGE = 120

    def __init__(self, path: str):
        self.path = path
        # Own lock: a tab's shell must not wait while the service is busy applying layers.
        self._lock = threading.Lock()
        self._records = self._load()

    def remember(self, record: dict) -> None:
        with self._lock:
            self._records = [r for r in self._records if r.get("id") != record.get("id")]
            self._records.append(record)
            self._save()

    def for_uid(self, uid: int | None) -> list[dict]:
        with self._lock:
            return [r for r in self._records if uid is not None and r.get("uid") == uid]

    def forget(self, uid: int | None, ids: set[str]) -> None:
        with self._lock:
            self._records = [r for r in self._records if not (r.get("uid") == uid and r.get("id") in ids)]
            self._save()

    def claim(self, uid: int | None, tty: str) -> dict | None:
        """Take the owner's newest Claude Code session closed on this terminal, so only the
        terminal's own shell resumes it and the tray app leaves it alone."""
        cutoff = time.time() - self.CLAIM_MAX_AGE
        with self._lock:
            matches = [r for r in self._records
                       if uid is not None and r.get("uid") == uid and r.get("kind") == "claude-code"
                       and r.get("closed_at", 0) >= cutoff and self._same_tty(r.get("tty"), tty)]
            if not matches:
                return None
            self._records = [r for r in self._records if r not in matches]
            self._save()
            return max(matches, key=lambda r: r.get("closed_at", 0))

    @staticmethod
    def _same_tty(recorded: str | None, asked: str | None) -> bool:
        """'/dev/pts/3' == '/dev/pts/3'; macOS ps says 'ttys003' where tty(1) says '/dev/ttys003'."""
        if not recorded or not asked:
            return False
        return recorded.removeprefix("/dev/") == asked.removeprefix("/dev/")

    def _load(self) -> list[dict]:
        try:
            with open(self.path, encoding="utf-8") as fh:
                data = json.load(fh)
        except (OSError, ValueError):
            return []
        cutoff = time.time() - self.MAX_AGE
        return [r for r in data if isinstance(r, dict) and r.get("closed_at", 0) > cutoff]

    def _save(self) -> None:
        try:
            os.makedirs(os.path.dirname(self.path), exist_ok=True)
            tmp = self.path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(self._records, fh)
            os.chmod(tmp, 0o600)
            os.replace(tmp, self.path)
        except OSError:
            pass
