import json
import os
import subprocess
import sys
import tempfile
import unittest

from geowarden import config, geo
from geowarden.daemon import Guard
from geowarden.enforce import processes
from geowarden.gui import reopen


def fake_proc(root, pid, exe, argv, cwd, env, tty="/dev/pts/3", ppid=1):
    d = os.path.join(root, str(pid))
    os.makedirs(os.path.join(d, "fd"))
    with open(os.path.join(d, "cmdline"), "wb") as fh:
        fh.write(b"\0".join(a.encode() for a in argv) + b"\0")
    with open(os.path.join(d, "environ"), "wb") as fh:
        fh.write(b"\0".join(f"{k}={v}".encode() for k, v in env.items()) + b"\0")
    with open(os.path.join(d, "stat"), "w") as fh:
        fh.write(f"{pid} (claude) S {ppid} 0 0\n")
    os.symlink(exe, os.path.join(d, "exe"))
    os.symlink(cwd, os.path.join(d, "cwd"))
    os.symlink(tty, os.path.join(d, "fd", "0"))


class DescribeTests(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.cfgdir = tempfile.mkdtemp()
        os.makedirs(os.path.join(self.cfgdir, "sessions"))
        self.provider = processes.LinuxProcs(self.root)

    def proc(self, pid):
        return self.provider.snapshot()[pid]

    def test_claude_code_session_from_session_file(self):
        with open(os.path.join(self.cfgdir, "sessions", "4242.json"), "w") as fh:
            json.dump({"sessionId": "abc-123", "cwd": "/work/proj", "kind": "interactive", "name": "proj"}, fh)
        fake_proc(self.root, 4242, "/home/u/.local/share/claude/versions/2.1.0", ["claude"], "/tmp",
                  {"CLAUDE_CONFIG_DIR": self.cfgdir, "GNOME_TERMINAL_SCREEN": "/x"})
        rec = processes.describe(self.proc(4242), self.provider)
        self.assertEqual(rec["kind"], "claude-code")
        self.assertEqual(rec["session_id"], "abc-123")
        self.assertEqual(rec["cwd"], "/work/proj")
        self.assertEqual(rec["terminal"], "gnome-terminal")
        self.assertEqual(rec["uid"], os.getuid())

    def test_resume_flag_fallback_and_print_mode_skipped(self):
        fake_proc(self.root, 10, "/x/claude/versions/1", ["claude", "--resume", "zzz"], "/tmp",
                  {"CLAUDE_CONFIG_DIR": self.cfgdir})
        self.assertEqual(processes.describe(self.proc(10), self.provider)["session_id"], "zzz")
        fake_proc(self.root, 11, "/x/claude/versions/1", ["claude", "-p", "hi"], "/tmp",
                  {"CLAUDE_CONFIG_DIR": self.cfgdir}, tty="pipe:[1]")
        self.assertIsNone(processes.describe(self.proc(11), self.provider))

    def test_sdk_sessions_not_reopened(self):
        with open(os.path.join(self.cfgdir, "sessions", "12.json"), "w") as fh:
            json.dump({"sessionId": "s", "kind": "sdk"}, fh)
        fake_proc(self.root, 12, "/x/claude/versions/1", ["claude"], "/tmp", {"CLAUDE_CONFIG_DIR": self.cfgdir})
        self.assertIsNone(processes.describe(self.proc(12), self.provider))

    def test_helpers_skipped_parent_described(self):
        fake_proc(self.root, 20, "/usr/lib/claude-desktop/electron", ["claude-desktop"], "/tmp", {})
        fake_proc(self.root, 21, "/usr/lib/claude-desktop/electron", ["claude-desktop", "--type=renderer"],
                  "/tmp", {}, ppid=20)
        procs = self.provider.snapshot()
        from geowarden import services
        found = processes.find_matching([services.CLAUDE.matches_process], procs)
        self.assertEqual(set(found), {20, 21})
        self.assertEqual(found[21].ppid, 20)


class PlanTests(unittest.TestCase):
    def test_gnome_terminal_resume(self):
        rec = {"kind": "claude-code", "session_id": "abc", "cwd": "/tmp", "terminal": "gnome-terminal"}
        argv, cwd = reopen.plan(rec, which=lambda n: f"/usr/bin/{n}")
        self.assertEqual(argv[:3], ["gnome-terminal", "--working-directory=/tmp", "--"])
        self.assertIn("claude --resume abc;", argv[-1])
        self.assertIn("; exec", argv[-1])
        self.assertEqual(cwd, "/tmp")

    def test_resume_goes_through_shell_function_when_defined(self):
        # A tab the tray reopens must resume via the GeoWarden `claude` function, so the next
        # close is resumed in that same tab too.
        script = reopen.resume_script({"session_id": "abc"}, "/nonexistent/claude", "true")
        out = subprocess.run(["bash", "-c", 'claude() { echo "function $*"; }; ' + script],
                             capture_output=True, text=True, timeout=10).stdout
        self.assertEqual(out.strip(), "function --resume abc")

    def test_resume_falls_back_to_binary_path(self):
        bindir = tempfile.mkdtemp()
        binary = os.path.join(bindir, "claude-bin")
        with open(binary, "w") as fh:
            fh.write('#!/bin/sh\necho "binary $*"\n')
        os.chmod(binary, 0o755)
        script = reopen.resume_script({"session_id": "abc"}, binary, "true")
        out = subprocess.run(["bash", "-c", script], capture_output=True, text=True, timeout=10,
                             env={"PATH": "/usr/bin:/bin"}).stdout
        self.assertEqual(out.strip(), "binary --resume abc")

    def test_continue_when_no_session_and_missing_cwd(self):
        rec = {"kind": "claude-code", "session_id": None, "cwd": "/does/not/exist", "terminal": None}
        argv, cwd = reopen.plan(rec, which=lambda n: "/usr/bin/konsole" if n == "konsole" else None)
        self.assertEqual(argv[0], "konsole")
        self.assertIn("--continue", argv[-1])
        self.assertEqual(cwd, os.path.expanduser("~"))

    def test_batch_opens_one_gnome_terminal_window_with_tabs(self):
        recs = [{"kind": "claude-code", "session_id": sid, "cwd": "/tmp", "terminal": "gnome-terminal"}
                for sid in ("a1", "b2", "c3")]
        launches = reopen.plan_all(recs, which=lambda n: f"/usr/bin/{n}")
        self.assertEqual(len(launches), 1)
        argv, cwd, opened = launches[0]
        self.assertEqual(argv[0], "gnome-terminal")
        self.assertEqual(argv.count("--window"), 1)
        self.assertEqual(argv.count("--tab"), 2)
        self.assertNotIn("--", argv)
        cmds = [a for a in argv if a.startswith("--command=")]
        self.assertEqual(len(cmds), 3)
        self.assertIn("--resume a1", cmds[0])
        self.assertIn("--resume c3", cmds[2])
        self.assertEqual(opened, recs)

    def test_batch_mixed_terminals_and_desktop(self):
        recs = [{"kind": "claude-code", "session_id": "a", "cwd": "/tmp", "terminal": "konsole"},
                {"kind": "claude-code", "session_id": "b", "cwd": "/tmp", "terminal": "konsole"},
                {"kind": "claude-desktop", "exe": sys.executable, "argv": ["claude-desktop"]}]
        launches = reopen.plan_all(recs, which=lambda n: f"/usr/bin/{n}")
        # konsole can't add tabs from the command line: one window per session, plus Desktop
        self.assertEqual([l[0][0] for l in launches], ["konsole", "konsole", sys.executable])

    def test_batch_xfce_uses_tabs(self):
        recs = [{"kind": "claude-code", "session_id": s, "cwd": "/tmp", "terminal": "xfce4-terminal"} for s in "xy"]
        (argv, _, _), = reopen.plan_all(recs, which=lambda n: f"/usr/bin/{n}")
        self.assertEqual(argv[:2], ["xfce4-terminal", "--window"])
        self.assertIn("--tab", argv)
        self.assertEqual(argv.count("-e"), 2)

    def test_no_terminal(self):
        self.assertIsNone(reopen.plan({"kind": "claude-code", "cwd": "/tmp"}, which=lambda n: None))


class FakeProcLayer:
    name = "processes"

    def __init__(self, records):
        self.records = records
        self.last_closed = len(records)
        self.recorder = None

    def is_applied(self):
        return False

    def apply(self):
        for record in self.records:
            self.recorder(record)

    def lift(self):
        pass


class GuardClosedTests(unittest.TestCase):
    def test_closed_sessions_per_owner_and_forget(self):
        import geowarden.daemon as d
        tmp = tempfile.mkdtemp()
        old = d.STATE_DIR
        d.STATE_DIR = tmp
        try:
            path = os.path.join(tmp, "config.json")
            config.save({**config.DEFAULTS, "paused": False}, path)
            recs = [{"id": "code:1000:a", "uid": 1000, "closed_at": 9e12},
                    {"id": "code:1001:b", "uid": 1001, "closed_at": 9e12}]
            country = {"v": "BR"}
            g = Guard(config_path=path, layers=[FakeProcLayer(recs)],
                      lookup=lambda: geo.GeoResult("1.1.1.1", country["v"], "t"),
                      zone_getter=lambda: "America/New_York", zone_setter=lambda z: None)
            g.check_once()
            self.assertEqual([r["id"] for r in g.snapshot(1000)["closed"]], ["code:1000:a"])
            self.assertEqual(g.snapshot(None)["closed"], [])
            g.handle("forget_closed", {"ids": ["code:1000:a", "code:1001:b"]}, uid=1000)
            self.assertEqual(g.snapshot(1000)["closed"], [])
            self.assertEqual(len(g.snapshot(1001)["closed"]), 1)  # another user's entry survives
            g2 = Guard(config_path=path, layers=[], lookup=g.lookup, zone_getter=g.zone_getter)
            self.assertEqual(len(g2.snapshot(1001)["closed"]), 1)  # persisted
        finally:
            d.STATE_DIR = old


if __name__ == "__main__":
    unittest.main()
