"""Tiny JSON-catalog localization. Drop a new <code>.json next to en.json to add a language."""

from __future__ import annotations

import json
import os
from functools import lru_cache

LOCALE_DIR = os.path.join(os.path.dirname(__file__), "locales")
FALLBACK = "en"


@lru_cache(maxsize=None)
def _catalog(code: str) -> dict:
    with open(os.path.join(LOCALE_DIR, f"{code}.json"), encoding="utf-8") as fh:
        return json.load(fh)


def languages() -> dict[str, str]:
    out = {}
    for name in sorted(os.listdir(LOCALE_DIR)):
        if name.endswith(".json"):
            code = name[:-5]
            out[code] = _catalog(code).get("name", code)
    return out


class Translator:
    def __init__(self, code: str = FALLBACK):
        self.set_language(code)

    def set_language(self, code: str) -> None:
        self.code = code if code in languages() else FALLBACK
        self.rtl = bool(_catalog(self.code).get("rtl", False))

    def __call__(self, key: str, **args) -> str:
        text = _catalog(self.code).get("messages", {}).get(key)
        if text is None:
            text = _catalog(FALLBACK).get("messages", {}).get(key, key)
        try:
            return text.format(**args)
        except (KeyError, IndexError, ValueError):
            return text
