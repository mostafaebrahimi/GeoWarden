"""The bash/zsh function printed by `geowarden shell-init`."""

from __future__ import annotations

import os

PATH = os.path.join(os.path.dirname(os.path.dirname(__file__)), "data", "claude-wrapper.sh")


def text() -> str:
    with open(PATH, encoding="utf-8") as fh:
        return fh.read()
