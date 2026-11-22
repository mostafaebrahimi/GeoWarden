"""What each guarded AI service looks like on an Ubuntu machine."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Callable


@dataclass(frozen=True)
class Service:
    name: str
    # Hostnames written to /etc/hosts and resolved for the firewall.
    hosts: tuple[str, ...]
    # Patterns for Chromium URLBlocklist / Firefox WebsiteFilter.
    url_patterns: tuple[str, ...]
    # Decides whether a process (exe path, argv) belongs to the service.
    matches_process: Callable[[str, list[str]], bool] | None = field(default=None, compare=False)


def _is_claude_process(exe: str, argv: list[str]) -> bool:
    exe_base = os.path.basename(exe)
    arg0 = os.path.basename(argv[0]) if argv else ""
    # Claude Desktop on macOS (main app and its Electron helpers).
    if "/Claude.app/Contents/" in exe:
        return True
    # Claude Desktop community builds for Linux.
    if exe_base == "claude-desktop" or arg0 == "claude-desktop" or "/claude-desktop/" in exe:
        return True
    # Native Claude Code: ~/.local/share/claude/versions/<ver>
    if "/claude/versions/" in exe:
        return True
    if arg0 == "claude" or exe_base == "claude":
        return True
    # npm Claude Code: node .../@anthropic-ai/claude-code/cli.js
    if exe_base.startswith("node") or arg0.startswith("node"):
        return any("@anthropic-ai/claude-code" in a for a in argv[1:3])
    return False


CLAUDE = Service(
    name="Claude",
    hosts=(
        "claude.ai", "www.claude.ai", "api.claude.ai",
        "claude.com", "www.claude.com",
        "anthropic.com", "www.anthropic.com", "api.anthropic.com",
        "console.anthropic.com", "statsig.anthropic.com",
        "platform.claude.com", "code.claude.com",
    ),
    url_patterns=("claude.ai", "claude.com", "anthropic.com"),
    matches_process=_is_claude_process,
)

SUPPORTED: tuple[Service, ...] = (CLAUDE,)


def all_hosts() -> list[str]:
    seen: list[str] = []
    for svc in SUPPORTED:
        seen.extend(h for h in svc.hosts if h not in seen)
    return seen


def all_url_patterns() -> list[str]:
    seen: list[str] = []
    for svc in SUPPORTED:
        seen.extend(p for p in svc.url_patterns if p not in seen)
    return seen
