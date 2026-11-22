"""Persistent settings stored as JSON (root-owned, world-readable)."""

from __future__ import annotations

import copy
import json
import os
import tempfile

from . import CONFIG_PATH

LAYERS = ("processes", "internet", "firewall", "hosts", "browsers")

DEFAULTS: dict = {
    # Installed paused so a fresh install never cuts off a running session.
    "paused": True,
    "country": "US",
    "interval_seconds": 30,
    "block_when_country_unknown": False,
    "reopen_closed_sessions": True,
    "language": "en",
    # "internet" is the all-traffic kill switch: off unless the user opts in.
    "layers": {"processes": True, "internet": False, "firewall": True, "hosts": True, "browsers": True},
    # country code -> list of IANA zone names; missing entries use tzdata defaults
    "custom_timezones": {},
}

MIN_INTERVAL, MAX_INTERVAL = 10, 3600


def _merge(base: dict, override: dict) -> dict:
    out = copy.deepcopy(base)
    for key, value in override.items():
        if key not in base:
            continue
        if isinstance(base[key], dict) and isinstance(value, dict) and key != "custom_timezones":
            out[key] = _merge(base[key], value)
        else:
            out[key] = value
    return out


def validate(cfg: dict) -> dict:
    """Return a cleaned copy; raises ValueError on unusable values."""
    cfg = _merge(DEFAULTS, cfg)
    country = str(cfg["country"]).upper()
    if len(country) != 2 or not country.isalpha():
        raise ValueError(f"invalid country code: {cfg['country']!r}")
    cfg["country"] = country
    try:
        interval = int(cfg["interval_seconds"])
    except (TypeError, ValueError) as exc:
        raise ValueError("interval_seconds must be a number") from exc
    cfg["interval_seconds"] = max(MIN_INTERVAL, min(MAX_INTERVAL, interval))
    cfg["paused"] = bool(cfg["paused"])
    cfg["block_when_country_unknown"] = bool(cfg["block_when_country_unknown"])
    cfg["reopen_closed_sessions"] = bool(cfg["reopen_closed_sessions"])
    cfg["layers"] = {name: bool(cfg["layers"].get(name, DEFAULTS["layers"][name])) for name in LAYERS}
    cfg["language"] = str(cfg["language"])
    zones = cfg["custom_timezones"]
    if not isinstance(zones, dict):
        raise ValueError("custom_timezones must be an object")
    cleaned = {}
    for code, names in zones.items():
        if not isinstance(names, list):
            raise ValueError("custom_timezones values must be lists")
        cleaned[str(code).upper()] = [str(n).strip() for n in names if str(n).strip()]
    cfg["custom_timezones"] = cleaned
    return cfg


def load(path: str = CONFIG_PATH) -> dict:
    try:
        with open(path, encoding="utf-8") as fh:
            return validate(json.load(fh))
    except (OSError, ValueError, json.JSONDecodeError):
        return copy.deepcopy(DEFAULTS)


def save(cfg: dict, path: str = CONFIG_PATH) -> None:
    cfg = validate(cfg)
    directory = os.path.dirname(path)
    os.makedirs(directory, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=directory, prefix=".config-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(cfg, fh, indent=2, ensure_ascii=False)
            fh.write("\n")
        os.chmod(tmp, 0o644)
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise
