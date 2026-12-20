"""Reopen Claude apps that the service closed while access was blocked.

Runs inside the user's desktop session (the tray app), never as root.
"""

from __future__ import annotations

import os
import shlex
import shutil
import subprocess

TERMINALS = (
    "gnome-terminal", "ptyxis", "konsole", "xfce4-terminal", "tilix",
    "kitty", "alacritty", "wezterm", "x-terminal-emulator",
)


def claude_binary(record: dict) -> str:
    found = shutil.which("claude")
    if found:
        return found
    local = os.path.expanduser("~/.local/bin/claude")
    if os.access(local, os.X_OK):
        return local
    return record.get("exe") or "claude"


def resume_script(record: dict, claude: str, shell: str) -> str:
    """Shell snippet run in the new terminal; leaves a shell open after Claude exits.

    `claude` by name is preferred: with `geowarden shell-init` loaded it is the shell function,
    so a later close is resumed in this same tab. The binary path is the fallback."""
    session = record.get("session_id")
    args = f"--resume {shlex.quote(session)}" if session else "--continue"
    resume = (f"if command -v claude >/dev/null 2>&1; then claude {args}; "
              f"else {shlex.quote(claude)} {args}; fi")
    return f"{resume}; exec {shlex.quote(shell)}"


def terminal_command(terminal: str, cwd: str, inner: list[str]) -> list[str]:
    if terminal == "gnome-terminal":
        return ["gnome-terminal", f"--working-directory={cwd}", "--", *inner]
    if terminal == "ptyxis":
        return ["ptyxis", "--new-window", f"--working-directory={cwd}", "--", *inner]
    if terminal == "konsole":
        return ["konsole", "--workdir", cwd, "-e", *inner]
    if terminal == "xfce4-terminal":
        return ["xfce4-terminal", f"--working-directory={cwd}", "-x", *inner]
    if terminal == "tilix":
        return ["tilix", "-w", cwd, "-e", shlex.join(inner)]
    if terminal == "kitty":
        return ["kitty", "--directory", cwd, *inner]
    if terminal == "alacritty":
        return ["alacritty", "--working-directory", cwd, "-e", *inner]
    if terminal == "wezterm":
        return ["wezterm", "start", "--cwd", cwd, "--", *inner]
    return [terminal, "-e", *inner]


def pick_terminal(hint: str | None, which=shutil.which) -> str | None:
    for name in ((hint,) if hint else ()) + TERMINALS:
        if name and which(name):
            return name
    return None


# Terminals that can open several tabs in one window from a single command line.
TAB_TERMINALS = ("gnome-terminal", "xfce4-terminal")


def tabs_command(terminal: str, items: list[tuple[str, list[str]]]) -> list[str]:
    """One new window holding a tab per (cwd, inner command)."""
    argv = [terminal]
    for i, (cwd, inner) in enumerate(items):
        argv += ["--window" if i == 0 else "--tab", f"--working-directory={cwd}"]
        if terminal == "gnome-terminal":
            argv.append(f"--command={shlex.join(inner)}")   # `--` can only end the whole command line
        else:
            argv += ["-e", shlex.join(inner)]
    return argv


def _cwd(record: dict) -> str:
    cwd = record.get("cwd") or os.path.expanduser("~")
    return cwd if os.path.isdir(cwd) else os.path.expanduser("~")


def _inner(record: dict) -> list[str]:
    shell = os.environ.get("SHELL") or "/bin/bash"
    return [shell, "-ic", resume_script(record, claude_binary(record), shell)]


def plan(record: dict, which=shutil.which) -> tuple[list[str], str] | None:
    """(argv, cwd) that reopens the record, or None when nothing suitable is installed."""
    cwd = _cwd(record)
    if record.get("kind") == "claude-desktop":
        exe = record.get("exe")
        if exe and os.access(exe, os.X_OK):
            return [exe, *record.get("argv", [])[1:]], cwd
        found = which("claude-desktop")
        return ([found], cwd) if found else None
    terminal = pick_terminal(record.get("terminal"), which)
    if not terminal:
        return None
    return terminal_command(terminal, cwd, _inner(record)), cwd


def plan_all(records: list[dict], which=shutil.which) -> list[tuple[list[str], str, list[dict]]]:
    """Launches for a batch of records: Claude Code sessions that share a tab-capable terminal open
    together as tabs of one window instead of one window each. Returns (argv, cwd, records)."""
    launches, groups = [], {}
    for rec in records:
        if rec.get("kind") != "claude-desktop":
            terminal = pick_terminal(rec.get("terminal"), which)
            if terminal in TAB_TERMINALS:
                groups.setdefault(terminal, []).append(rec)
                continue
        planned = plan(rec, which)
        if planned:
            launches.append((planned[0], planned[1], [rec]))
    for terminal, recs in groups.items():
        items = [(_cwd(r), _inner(r)) for r in recs]
        launches.append((tabs_command(terminal, items), items[0][0], recs))
    return launches


def _spawn(argv: list[str], cwd: str) -> bool:
    try:
        subprocess.Popen(argv, cwd=cwd, start_new_session=True,
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except OSError:
        return False
    return True


def reopen(record: dict) -> bool:
    planned = plan(record)
    return bool(planned) and _spawn(*planned)


def reopen_all(records: list[dict]) -> list[dict]:
    """Reopen a batch; returns the records that were launched."""
    opened = []
    for argv, cwd, recs in plan_all(records):
        if _spawn(argv, cwd):
            opened += recs
    return opened
