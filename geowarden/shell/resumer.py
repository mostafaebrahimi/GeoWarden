"""Run by the `claude` shell function after Claude Code exits: if GeoWarden closed the session
on this terminal, wait until the location matches again and hand back the session to resume."""

from __future__ import annotations

import sys
import time
from typing import Callable, TextIO

from .. import protocol
from ..i18n import Translator


class SameTabResumer:
    POLL_SECONDS = 3.0

    def __init__(self, call: Callable[..., dict] = protocol.call,
                 sleep: Callable[[float], None] = time.sleep, out: TextIO = sys.stderr):
        self.call = call
        self.sleep = sleep
        self.out = out
        self.t = Translator("en")

    def run(self, tty: str) -> str | None:
        """Session id to resume ('' means the most recent one in the folder), or None if
        GeoWarden did not close a session on this terminal."""
        try:
            record = self.call("claim_closed", tty=tty).get("record")
        except (protocol.ServiceUnavailable, protocol.RequestFailed):
            return None
        if not record:
            return None
        session = record.get("session_id") or ""
        try:
            self._wait_until_allowed()
        except KeyboardInterrupt:
            self._say("resume.cancelled", command=self._resume_command(session))
            raise
        self._say("resume.ready")
        return session

    def _wait_until_allowed(self) -> None:
        announced = False
        while True:
            snap = self._status()
            if snap and self._allowed(snap):
                return
            if not announced:
                self._say("resume.waiting")
                announced = True
            self.sleep(self.POLL_SECONDS)

    def _status(self) -> dict | None:
        try:
            snap = self.call("status")
        except (protocol.ServiceUnavailable, protocol.RequestFailed):
            return None  # the service may be restarting: keep waiting
        self.t.set_language(snap.get("config", {}).get("language", "en"))
        return snap

    @staticmethod
    def _allowed(snap: dict) -> bool:
        status = snap.get("status", {})
        return status.get("state") != "starting" and not status.get("blocked")

    @staticmethod
    def _resume_command(session: str) -> str:
        return f"claude --resume {session}" if session else "claude --continue"

    def _say(self, key: str, **args) -> None:
        print(f"GeoWarden: {self.t(key, **args)}", file=self.out, flush=True)
