"""Close running desktop/CLI apps that belong to a guarded service.

Before closing anything, each top-level app process is described (owner, folder,
Claude Code session id, terminal) so the user's tray/menu-bar app can reopen it once
the location matches again.

Process information comes from a small provider: /proc on Linux, ps/lsof on macOS.
"""

from __future__ import annotations

import json
import os
import pwd
import signal
import subprocess
import time
from dataclasses import dataclass, field
from typing import Callable

from .. import IS_MAC

Matcher = Callable[[str, list[str]], bool]

# Environment variables that identify the terminal that hosted a CLI session.
TERMINAL_HINTS = (
    ("GNOME_TERMINAL_SCREEN", None, "gnome-terminal"),
    ("PTYXIS_VERSION", None, "ptyxis"),
    ("KONSOLE_VERSION", None, "konsole"),
    ("TILIX_ID", None, "tilix"),
    ("KITTY_WINDOW_ID", None, "kitty"),
    ("ALACRITTY_SOCKET", None, "alacritty"),
    ("WEZTERM_PANE", None, "wezterm"),
    ("TERM_PROGRAM", "iTerm.app", "iTerm"),
    ("TERM_PROGRAM", "Apple_Terminal", "Terminal"),
)


@dataclass
class Proc:
    pid: int
    ppid: int
    uid: int
    exe: str
    argv: list[str]
    tty: str | None = None  # e.g. /dev/pts/3 or ttys003; None when not on a terminal
    env: dict[str, str] | None = field(default=None, repr=False)


class LinuxProcs:
    def __init__(self, root: str = "/proc"):
        self.root = root

    def snapshot(self) -> dict[int, Proc]:
        out: dict[int, Proc] = {}
        me = os.getpid()
        for entry in os.listdir(self.root):
            if not entry.isdigit():
                continue
            pid = int(entry)
            if pid in (me, 1):
                continue
            base = f"{self.root}/{pid}"
            try:
                with open(f"{base}/cmdline", "rb") as fh:
                    raw = fh.read()
                exe = os.readlink(f"{base}/exe").removesuffix(" (deleted)")
            except OSError:
                continue
            argv = [a.decode("utf-8", "replace") for a in raw.split(b"\0") if a]
            if not argv:
                continue
            try:
                with open(f"{base}/stat", encoding="utf-8", errors="replace") as fh:
                    ppid = int(fh.read().rsplit(")", 1)[1].split()[1])
            except (OSError, IndexError, ValueError):
                ppid = 0
            try:
                uid = os.stat(base).st_uid
            except OSError:
                continue
            try:
                tty = os.readlink(f"{base}/fd/0")
                tty = tty if tty.startswith("/dev/pts/") or tty.startswith("/dev/tty") else None
            except OSError:
                tty = None
            out[pid] = Proc(pid, ppid, uid, exe, argv, tty)
        return out

    def environ(self, proc: Proc) -> dict[str, str]:
        try:
            with open(f"{self.root}/{proc.pid}/environ", "rb") as fh:
                raw = fh.read()
        except OSError:
            return {}
        env = {}
        for item in raw.split(b"\0"):
            key, sep, value = item.partition(b"=")
            if sep:
                env[key.decode("utf-8", "replace")] = value.decode("utf-8", "replace")
        return env

    def cwd(self, proc: Proc) -> str | None:
        try:
            return os.readlink(f"{self.root}/{proc.pid}/cwd")
        except OSError:
            return None

    def alive(self, pid: int) -> bool:
        return os.path.exists(f"{self.root}/{pid}")


def _run(argv: list[str]) -> str:
    try:
        return subprocess.run(argv, capture_output=True, text=True, timeout=15).stdout
    except (OSError, subprocess.SubprocessError):
        return ""


class MacProcs:
    """ps/lsof based; `run` is injectable for tests."""

    def __init__(self, run: Callable[[list[str]], str] = _run):
        self.run = run

    def snapshot(self) -> dict[int, Proc]:
        me = os.getpid()
        # comm (full executable path) is last so that spaces in paths survive the split.
        meta = self.run(["ps", "-axww", "-o", "pid=,ppid=,uid=,tty=,comm="])
        args = self.run(["ps", "-axww", "-o", "pid=,args="])
        argv_by_pid: dict[int, list[str]] = {}
        for line in args.splitlines():
            parts = line.strip().split(None, 1)
            if parts and parts[0].isdigit():
                argv_by_pid[int(parts[0])] = parts[1].split() if len(parts) > 1 else []
        out: dict[int, Proc] = {}
        for line in meta.splitlines():
            parts = line.strip().split(None, 4)
            if len(parts) < 5 or not parts[0].isdigit():
                continue
            pid, ppid, uid, tty, exe = int(parts[0]), int(parts[1]), int(parts[2]), parts[3], parts[4]
            if pid in (me, 1, 0):
                continue
            argv = argv_by_pid.get(pid) or [exe]
            out[pid] = Proc(pid, ppid, uid, exe, argv, None if tty in ("??", "-") else tty)
        return out

    def environ(self, proc: Proc) -> dict[str, str]:
        # `ps -E` appends the environment after the command; only KEY=VALUE tokens are kept.
        text = self.run(["ps", "-E", "-ww", "-o", "command=", "-p", str(proc.pid)])
        env = {}
        for token in text.split():
            key, sep, value = token.partition("=")
            if sep and key.replace("_", "").isalnum() and key.upper() == key:
                env[key] = value
        return env

    def cwd(self, proc: Proc) -> str | None:
        text = self.run(["lsof", "-a", "-p", str(proc.pid), "-d", "cwd", "-Fn"])
        for line in text.splitlines():
            if line.startswith("n"):
                return line[1:]
        return None

    def alive(self, pid: int) -> bool:
        try:
            os.kill(pid, 0)
            return True
        except ProcessLookupError:
            return False
        except PermissionError:
            return True


def default_provider():
    return MacProcs() if IS_MAC else LinuxProcs()


def find_matching(matchers: list[Matcher], procs: dict[int, Proc]) -> dict[int, Proc]:
    return {
        pid: p for pid, p in procs.items()
        if any(m(p.exe, p.argv) for m in matchers) and "geowarden" not in " ".join(p.argv[:2]).lower()
    }


def _claude_session_file(pid: int, uid: int, env: dict[str, str]) -> dict:
    config_dir = env.get("CLAUDE_CONFIG_DIR")
    if not config_dir:
        try:
            config_dir = os.path.join(pwd.getpwuid(uid).pw_dir, ".claude")
        except KeyError:
            return {}
    try:
        with open(os.path.join(config_dir, "sessions", f"{pid}.json"), encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _arg_after(argv: list[str], *flags: str) -> str | None:
    for i, arg in enumerate(argv):
        for flag in flags:
            if arg == flag and i + 1 < len(argv):
                return argv[i + 1]
            if arg.startswith(flag + "="):
                return arg.split("=", 1)[1]
    return None


def _is_desktop(proc: Proc) -> bool:
    return ("claude-desktop" in proc.exe or "/Claude.app/" in proc.exe
            or (bool(proc.argv) and os.path.basename(proc.argv[0]) == "claude-desktop"))


def describe(proc: Proc, provider) -> dict | None:
    """Everything needed to reopen this app later, or None if it shouldn't be reopened."""
    env = provider.environ(proc)
    cwd = provider.cwd(proc) or env.get("PWD") or "/"
    terminal = next((name for var, value, name in TERMINAL_HINTS
                     if var in env and (value is None or env[var] == value)), None)
    record = {"uid": proc.uid, "cwd": cwd, "exe": proc.exe, "argv": proc.argv,
              "terminal": terminal, "tty": proc.tty, "closed_at": time.time()}

    if _is_desktop(proc):
        record.update(kind="claude-desktop", id=f"desktop:{proc.uid}")
        return record

    info = _claude_session_file(proc.pid, proc.uid, env)
    kind = info.get("kind")
    if kind and kind != "interactive":
        return None  # SDK / print-mode runs are not something to reopen
    if not kind and (not proc.tty or "-p" in proc.argv or "--print" in proc.argv):
        return None
    session = info.get("sessionId") or _arg_after(proc.argv, "--resume", "-r", "--session-id")
    record.update(
        kind="claude-code",
        session_id=session,
        cwd=info.get("cwd") or cwd,
        name=info.get("name"),
        id=f"code:{proc.uid}:{session or cwd}",
    )
    return record


class ProcessLayer:
    """Unlike the other layers this acts on every check while blocked; lifting is a no-op.

    `recorder` receives a description of each app before it is closed, so the record already
    exists when the shell that ran it looks for it.
    """

    name = "processes"

    def __init__(self, matchers: list[Matcher], grace_seconds: float = 3.0, provider=None):
        self.matchers = matchers
        self.grace = grace_seconds
        self.provider = provider or default_provider()
        self.last_closed = 0
        self.recorder: Callable[[dict], None] = lambda record: None

    def is_applied(self) -> bool:
        return False

    def apply(self) -> None:
        found = find_matching(self.matchers, self.provider.snapshot())
        self.last_closed = 0
        for pid, proc in found.items():
            if proc.ppid in found:
                continue  # a helper of an app we already handle (Electron children, etc.)
            try:
                record = describe(proc, self.provider)
            except Exception:
                record = None
            if record:
                self.recorder(record)
        for pid in found:
            try:
                os.kill(pid, signal.SIGTERM)
                self.last_closed += 1
            except ProcessLookupError:
                pass
        if not found:
            return
        deadline = time.monotonic() + self.grace
        remaining = set(found)
        while remaining and time.monotonic() < deadline:
            time.sleep(0.2)
            remaining = {p for p in remaining if self.provider.alive(p)}
        for pid in remaining:
            try:
                os.kill(pid, signal.SIGKILL)
            except ProcessLookupError:
                pass

    def lift(self) -> None:
        pass
