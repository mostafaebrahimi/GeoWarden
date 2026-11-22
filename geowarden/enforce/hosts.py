"""Sinkhole service hostnames in /etc/hosts inside a clearly marked block."""

from __future__ import annotations

import os
import subprocess
import tempfile

from .. import IS_MAC

BEGIN = "# >>> GeoWarden managed block (do not edit) >>>"
END = "# <<< GeoWarden managed block <<<"


def strip_block(text: str) -> str:
    out, inside = [], False
    for line in text.splitlines(keepends=True):
        stripped = line.strip()
        if stripped == BEGIN:
            inside = True
            continue
        if stripped == END:
            inside = False
            continue
        if not inside:
            out.append(line)
    return "".join(out)


def build_block(hostnames: list[str]) -> str:
    lines = [BEGIN]
    for host in hostnames:
        lines.append(f"0.0.0.0 {host}")
        lines.append(f"::0 {host}")
    lines.append(END)
    return "\n".join(lines) + "\n"


def with_block(text: str, hostnames: list[str]) -> str:
    base = strip_block(text)
    if base and not base.endswith("\n"):
        base += "\n"
    return base + build_block(hostnames)


def flush_mac_dns() -> None:
    """macOS caches lookups in mDNSResponder; without this /etc/hosts changes apply late."""
    for argv in (["dscacheutil", "-flushcache"], ["killall", "-HUP", "mDNSResponder"]):
        try:
            subprocess.run(argv, capture_output=True, timeout=10)
        except (OSError, subprocess.SubprocessError):
            pass


class HostsLayer:
    name = "hosts"

    def __init__(self, hostnames: list[str], path: str = "/etc/hosts"):
        self.hostnames = hostnames
        self.path = path

    def _read(self) -> str:
        with open(self.path, encoding="utf-8") as fh:
            return fh.read()

    def _write(self, text: str) -> None:
        st = os.stat(self.path)
        real = os.path.realpath(self.path)  # /etc is a symlink to /private/etc on macOS
        directory = os.path.dirname(real)
        fd, tmp = tempfile.mkstemp(dir=directory, prefix=".hosts-geowarden-")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(text)
            os.chmod(tmp, st.st_mode & 0o7777)
            try:
                os.chown(tmp, st.st_uid, st.st_gid)
            except PermissionError:
                pass
            os.replace(tmp, real)
        except BaseException:
            if os.path.exists(tmp):
                os.unlink(tmp)
            raise
        if IS_MAC and self.path == "/etc/hosts":
            flush_mac_dns()

    def is_applied(self) -> bool:
        try:
            return BEGIN in self._read()
        except OSError:
            return False

    def apply(self) -> None:
        current = self._read()
        wanted = with_block(current, self.hostnames)
        if wanted != current:
            self._write(wanted)

    def lift(self) -> None:
        current = self._read()
        if BEGIN in current:
            self._write(strip_block(current))
