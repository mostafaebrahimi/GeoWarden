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
    """Shell snippet run in the new terminal; leaves a shell open after Claude exits."""
    session = record.get("session_id")
    resume = f"{shlex.quote(claude)} --resume {shlex.quote(session)}" if session else f"{shlex.quote(claude)} --continue"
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


def plan(record: dict, which=shutil.which) -> tuple[list[str], str] | None:
    """(argv, cwd) that reopens the record, or None when nothing suitable is installed."""
    cwd = record.get("cwd") or os.path.expanduser("~")
    if not os.path.isdir(cwd):
        cwd = os.path.expanduser("~")
    if record.get("kind") == "claude-desktop":
        exe = record.get("exe")
        if exe and os.access(exe, os.X_OK):
            return [exe, *record.get("argv", [])[1:]], cwd
        found = which("claude-desktop")
        return ([found], cwd) if found else None
    terminal = pick_terminal(record.get("terminal"), which)
    if not terminal:
        return None
    shell = os.environ.get("SHELL") or "/bin/bash"
    inner = [shell, "-ic", resume_script(record, claude_binary(record), shell)]
    return terminal_command(terminal, cwd, inner), cwd


def reopen(record: dict) -> bool:
    planned = plan(record)
    if not planned:
        return False
    argv, cwd = planned
    try:
        subprocess.Popen(argv, cwd=cwd, start_new_session=True,
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except OSError:
        return False
    return True
