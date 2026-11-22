"""Public IP country lookup with a primary and a fallback provider."""

from __future__ import annotations

import json
import urllib.request
from dataclasses import dataclass

USER_AGENT = "geowarden-ubuntu"


@dataclass
class GeoResult:
    ip: str | None
    country: str | None
    provider: str | None
    error: str | None = None


def _fetch_json(url: str, timeout: float) -> dict:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read(64 * 1024).decode("utf-8"))


def _country_is(timeout: float) -> GeoResult:
    data = _fetch_json("https://api.country.is/", timeout)
    return GeoResult(ip=data.get("ip"), country=data.get("country"), provider="country.is")


def _ipinfo(timeout: float) -> GeoResult:
    data = _fetch_json("https://ipinfo.io/json", timeout)
    return GeoResult(ip=data.get("ip"), country=data.get("country"), provider="ipinfo.io")


PROVIDERS = (_country_is, _ipinfo)


def lookup(timeout: float = 8.0, providers=PROVIDERS) -> GeoResult:
    errors = []
    for provider in providers:
        try:
            result = provider(timeout)
        except Exception as exc:  # network, TLS, JSON – try the next provider
            errors.append(f"{provider.__name__.strip('_')}: {exc}")
            continue
        if result.country and len(result.country) == 2:
            result.country = result.country.upper()
            return result
        errors.append(f"{result.provider}: no country in response")
    return GeoResult(ip=None, country=None, provider=None, error="; ".join(errors))
