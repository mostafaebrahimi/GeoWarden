"""Country and time zone data taken from the system tzdata tables."""

from __future__ import annotations

import os
import re
import subprocess
from functools import lru_cache

from . import IS_MAC

ZONEINFO = "/usr/share/zoneinfo"
# Copies of the public-domain tzdata tables, used when the OS doesn't ship them.
BUNDLED = os.path.join(os.path.dirname(__file__), "data")


def _table(zoneinfo: str, name: str) -> str:
    path = os.path.join(zoneinfo, name)
    return path if os.path.exists(path) else os.path.join(BUNDLED, name)
_VALID = re.compile(r"^[A-Za-z0-9_+\-]+(/[A-Za-z0-9_+\-]+)*$")


@lru_cache(maxsize=1)
def countries(zoneinfo: str = ZONEINFO) -> dict[str, str]:
    """ISO code -> English country name."""
    out: dict[str, str] = {}
    with open(_table(zoneinfo, "iso3166.tab"), encoding="utf-8") as fh:
        for line in fh:
            if line.startswith("#") or "\t" not in line:
                continue
            code, name = line.rstrip("\n").split("\t", 1)
            out[code.strip()] = name.strip()
    return out


@lru_cache(maxsize=1)
def zones_by_country(zoneinfo: str = ZONEINFO) -> dict[str, list[str]]:
    """ISO code -> zones, from zone.tab (one country per line, stable names)."""
    out: dict[str, list[str]] = {}
    with open(_table(zoneinfo, "zone.tab"), encoding="utf-8") as fh:
        for line in fh:
            if line.startswith("#"):
                continue
            parts = line.rstrip("\n").split("\t")
            if len(parts) >= 3:
                out.setdefault(parts[0], []).append(parts[2])
    return out


def default_zones(country: str) -> list[str]:
    return list(zones_by_country().get(country.upper(), []))


def allowed_zones(cfg: dict) -> list[str]:
    custom = cfg.get("custom_timezones", {}).get(cfg["country"])
    return list(custom) if custom else default_zones(cfg["country"])


def is_valid_zone(name: str, zoneinfo: str = ZONEINFO) -> bool:
    if not name or not _VALID.match(name) or ".." in name:
        return False
    path = os.path.join(zoneinfo, name)
    return os.path.isfile(path)


def zone_from_localtime(target: str) -> str | None:
    """'/var/db/timezone/zoneinfo/Europe/Berlin' -> 'Europe/Berlin'."""
    marker = "zoneinfo/"
    if marker in target:
        return target.rsplit(marker, 1)[1] or None
    return None


def current_zone() -> str:
    if IS_MAC:
        try:
            return zone_from_localtime(os.readlink("/etc/localtime")) or "UTC"
        except OSError:
            return "UTC"
    try:
        out = subprocess.run(
            ["timedatectl", "show", "-p", "Timezone", "--value"],
            capture_output=True, text=True, timeout=5, check=True,
        ).stdout.strip()
        if out:
            return out
    except (OSError, subprocess.SubprocessError):
        pass
    return zone_from_localtime(os.path.realpath("/etc/localtime")) or "UTC"


def same_zone(a: str, b: str, zoneinfo: str = ZONEINFO) -> bool:
    """True for identical names or aliases that point at the same tzdata file."""
    if a == b:
        return True
    if not (is_valid_zone(a, zoneinfo) and is_valid_zone(b, zoneinfo)):
        return False
    pa, pb = os.path.join(zoneinfo, a), os.path.join(zoneinfo, b)
    try:
        if os.path.samefile(pa, pb):
            return True
        # macOS ships aliases as separate copies rather than links: compare the rules.
        if os.path.getsize(pa) != os.path.getsize(pb):
            return False
        with open(pa, "rb") as fa, open(pb, "rb") as fb:
            return fa.read() == fb.read()
    except OSError:
        return False


def zone_allowed(zone: str, allowed: list[str]) -> bool:
    return any(same_zone(zone, z) for z in allowed)


def set_zone(name: str) -> None:
    if not is_valid_zone(name):
        raise ValueError(f"unknown time zone: {name}")
    if IS_MAC:
        res = subprocess.run(["systemsetup", "-settimezone", name], capture_output=True, text=True, timeout=30)
        if res.returncode != 0 or current_zone() != name:
            # systemsetup can be restricted on newer macOS; the symlink is what it changes anyway.
            target = f"/var/db/timezone/zoneinfo/{name}"
            if not os.path.exists(target):
                target = os.path.join(ZONEINFO, name)
            tmp = "/etc/.localtime-geowarden"
            if os.path.lexists(tmp):
                os.unlink(tmp)
            os.symlink(target, tmp)
            os.replace(tmp, "/etc/localtime")
            subprocess.run(["notifyutil", "-p", "com.apple.system.timezone"], capture_output=True, timeout=10)
        return
    subprocess.run(["timedatectl", "set-timezone", name], check=True, capture_output=True, timeout=15)
