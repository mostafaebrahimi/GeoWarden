"""Resuming a closed Claude Code session in the terminal tab it was closed in."""

import io
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import unittest

from geowarden import config, geo, protocol
from geowarden.closed_sessions import ClosedSessions
from geowarden.daemon import Guard
from geowarden.enforce import processes
from geowarden.shell import snippet
from geowarden.shell.resumer import SameTabResumer


def code_record(uid=1000, tty="/dev/pts/3", session="s1", closed_at=None, kind="claude-code"):
    return {"id": f"code:{uid}:{session}", "uid": uid, "kind": kind, "session_id": session,
            "tty": tty, "cwd": "/tmp", "closed_at": time.time() if closed_at is None else closed_at}


class ClosedSessionsTests(unittest.TestCase):
    def setUp(self):
        self.path = os.path.join(tempfile.mkdtemp(), "closed.json")
        self.store = ClosedSessions(self.path)

    def test_claim_takes_record_for_same_owner_and_terminal(self):
        self.store.remember(code_record(tty="/dev/pts/3", session="mine"))
        self.store.remember(code_record(tty="/dev/pts/4", session="other-tab"))
        claimed = self.store.claim(uid=1000, tty="/dev/pts/3")
        self.assertEqual(claimed["session_id"], "mine")
        self.assertEqual([r["session_id"] for r in self.store.for_uid(1000)], ["other-tab"])

    def test_claim_matches_macos_tty_names(self):
        self.store.remember(code_record(tty="ttys003"))
        self.assertIsNotNone(self.store.claim(uid=1000, tty="/dev/ttys003"))

    def test_claim_ignores_other_users_old_records_and_desktop(self):
        self.store.remember(code_record(uid=1001, session="a"))
        self.store.remember(code_record(session="b", closed_at=time.time() - 3600))
        self.store.remember(code_record(session="c", kind="claude-desktop"))
        self.assertIsNone(self.store.claim(uid=1000, tty="/dev/pts/3"))
        self.assertEqual(len(self.store.for_uid(1000)), 2)

    def test_claim_is_persisted(self):
        self.store.remember(code_record())
        self.store.claim(uid=1000, tty="/dev/pts/3")
        self.assertEqual(ClosedSessions(self.path).for_uid(1000), [])


class GuardClaimTests(unittest.TestCase):
    def make(self, **cfg):
        import geowarden.daemon as d
        tmp = tempfile.mkdtemp()
        self._old_state, d.STATE_DIR = d.STATE_DIR, tmp
        self.addCleanup(setattr, d, "STATE_DIR", self._old_state)
        path = os.path.join(tmp, "config.json")
        config.save({**config.DEFAULTS, "paused": False, **cfg}, path)
        return Guard(config_path=path, layers=[], lookup=lambda: geo.GeoResult("1.1.1.1", "US", "t"),
                     zone_getter=lambda: "America/New_York", zone_setter=lambda z: None)

    def test_claimed_session_is_not_left_for_the_tray(self):
        g = self.make()
        g.sessions.remember(code_record())
        reply = g.handle("claim_closed", {"tty": "/dev/pts/3"}, uid=1000)
        self.assertEqual(reply["record"]["session_id"], "s1")
        self.assertEqual(g.snapshot(1000)["closed"], [])

    def test_nothing_claimed_when_reopening_is_off(self):
        g = self.make(reopen_closed_sessions=False)
        g.sessions.remember(code_record())
        self.assertIsNone(g.handle("claim_closed", {"tty": "/dev/pts/3"}, uid=1000)["record"])


class RecordBeforeKillTests(unittest.TestCase):
    """The record must exist before the process dies, or the tab's shell could ask too early."""

    def test_recorder_runs_while_process_still_alive(self):
        cfgdir = tempfile.mkdtemp()
        child = subprocess.Popen(["sleep", "30"])
        self.addCleanup(child.kill)
        proc = processes.Proc(child.pid, 1, os.getuid(), "/x/claude/versions/1", ["claude"], "/dev/pts/9")

        class Provider:
            def snapshot(self):
                return {child.pid: proc}

            def environ(self, _proc):
                return {"CLAUDE_CONFIG_DIR": cfgdir}

            def cwd(self, _proc):
                return "/tmp"

            def alive(self, pid):
                return child.poll() is None

        seen = []
        layer = processes.ProcessLayer([lambda exe, argv: True], grace_seconds=2, provider=Provider())
        layer.recorder = lambda rec: seen.append((rec, child.poll() is None))
        layer.apply()
        child.wait(timeout=5)
        self.assertEqual(len(seen), 1)
        record, was_alive = seen[0]
        self.assertTrue(was_alive)
        self.assertEqual(record["tty"], "/dev/pts/9")


class FakeService:
    def __init__(self, replies):
        self.replies = list(replies)
        self.calls = []

    def __call__(self, command, **params):
        self.calls.append((command, params))
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply


def status(state, blocked):
    return {"status": {"state": state, "blocked": blocked}, "config": {"language": "en"}}


class ResumerTests(unittest.TestCase):
    def test_nothing_to_resume(self):
        service = FakeService([{"record": None}])
        out = io.StringIO()
        self.assertIsNone(SameTabResumer(service, sleep=lambda s: None, out=out).run("/dev/pts/3"))
        self.assertEqual(out.getvalue(), "")

    def test_waits_until_allowed_then_returns_session(self):
        service = FakeService([
            {"record": code_record(session="abc")},
            status("blocked", True),
            protocol.ServiceUnavailable("restarting"),
            status("protected", False),
        ])
        out = io.StringIO()
        resumed = SameTabResumer(service, sleep=lambda s: None, out=out).run("/dev/pts/3")
        self.assertEqual(resumed, "abc")
        self.assertEqual(service.calls[0], ("claim_closed", {"tty": "/dev/pts/3"}))
        self.assertIn("GeoWarden", out.getvalue())


@unittest.skipUnless(shutil.which("bash"), "bash not installed")
class ShellSnippetTests(unittest.TestCase):
    """Runs the real snippet with stand-in `claude` and `geowarden` commands."""

    def fake(self, directory, name, body):
        path = os.path.join(directory, name)
        with open(path, "w") as fh:
            fh.write("#!/bin/sh\n" + body)
        os.chmod(path, os.stat(path).st_mode | stat.S_IEXEC)

    def run_shell(self, shell):
        bindir = tempfile.mkdtemp()
        log = os.path.join(bindir, "claude.log")
        # claude: closed by GeoWarden the first time, ends normally when resumed.
        self.fake(bindir, "claude", f'echo "$*" >> {log}\n[ "$1" = "--resume" ] && exit 0\nexit 143\n')
        # geowarden: one closed session to resume, then nothing.
        state = os.path.join(bindir, "resumed")
        self.fake(bindir, "geowarden",
                  f'[ -e {state} ] && exit 1\ntouch {state}\necho sid-1\n')
        script = snippet.text() + "\nclaude --model x\n"
        env = {**os.environ, "PATH": bindir + os.pathsep + os.environ["PATH"]}
        subprocess.run([shell, "-c", script], env=env, check=False, timeout=20, stdin=subprocess.DEVNULL)
        with open(log) as fh:
            return fh.read().splitlines()

    def test_bash_resumes_in_same_shell(self):
        self.assertEqual(self.run_shell("bash"), ["--model x", "--resume sid-1"])

    @unittest.skipUnless(shutil.which("zsh"), "zsh not installed")
    def test_zsh_resumes_in_same_shell(self):
        self.assertEqual(self.run_shell("zsh"), ["--model x", "--resume sid-1"])


if __name__ == "__main__":
    unittest.main()
