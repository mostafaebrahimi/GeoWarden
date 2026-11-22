"""macOS packet filter (pf) versions of the firewall and kill-switch layers.

Rules live in their own anchors under "com.apple/", which the stock /etc/pf.conf already
evaluates, so the system pf.conf is never edited. pf is switched on with a reference
token (`pfctl -E`) and released with `pfctl -X`, so pf goes back to its previous on/off
state when GeoWarden lifts its rules.
"""

from __future__ import annotations

import os
import re
import subprocess

from .. import STATE_DIR
from .firewall import resolve
from .internet import LOCAL_V4, LOCAL_V6

FIREWALL_ANCHOR = "com.apple/geowarden"
KILLSWITCH_ANCHOR = "com.apple/geowarden-killswitch"


def _pfctl(args: list[str], stdin: str | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(["pfctl", *args], input=stdin, capture_output=True, text=True, timeout=15)


def parse_token(output: str) -> str | None:
    match = re.search(r"Token\s*:\s*(\d+)", output)
    return match.group(1) if match else None


def firewall_rules(v4: set[str], v6: set[str]) -> str:
    addrs = sorted(v4) + sorted(v6)
    return (
        f"table <geowarden_block> persist {{ {', '.join(addrs)} }}\n"
        "block return out quick to <geowarden_block>\n"
    )


def killswitch_rules() -> str:
    local = ", ".join(LOCAL_V4 + LOCAL_V6)
    return (
        "pass out quick on lo0 all\n"
        f"pass out quick to {{ {local} }}\n"
        # root: the service's own location checks, system VPN/network daemons.
        # _mdnsresponder: every DNS lookup on macOS goes through it.
        "pass out quick proto { tcp, udp } user { root, _mdnsresponder }\n"
        "block return out quick all\n"
    )


class PfAnchor:
    def __init__(self, anchor: str, state_dir: str = STATE_DIR):
        self.anchor = anchor
        self.token_file = os.path.join(state_dir, "pf-token-" + anchor.replace("/", "_"))

    def loaded(self) -> bool:
        res = _pfctl(["-a", self.anchor, "-s", "rules"])
        return res.returncode == 0 and bool(res.stdout.strip())

    def load(self, rules: str) -> None:
        res = _pfctl(["-a", self.anchor, "-f", "-"], stdin=rules)
        if res.returncode != 0:
            raise RuntimeError(res.stderr.strip() or "pfctl failed")
        if not os.path.exists(self.token_file):
            enabled = _pfctl(["-E"])
            token = parse_token(enabled.stdout + enabled.stderr)
            if token:
                os.makedirs(os.path.dirname(self.token_file), exist_ok=True)
                with open(self.token_file, "w", encoding="utf-8") as fh:
                    fh.write(token)

    def flush(self) -> None:
        _pfctl(["-a", self.anchor, "-F", "all"])
        if os.path.exists(self.token_file):
            with open(self.token_file, encoding="utf-8") as fh:
                token = fh.read().strip()
            if token:
                _pfctl(["-X", token])
            os.unlink(self.token_file)


class PfFirewallLayer:
    name = "firewall"

    def __init__(self, hostnames: list[str]):
        self.hostnames = hostnames
        self.v4: set[str] = set()
        self.v6: set[str] = set()
        self.pf = PfAnchor(FIREWALL_ANCHOR)

    def is_applied(self) -> bool:
        return self.pf.loaded()

    def apply(self) -> None:
        v4, v6 = resolve(self.hostnames)
        self.v4 |= v4
        self.v6 |= v6
        if not (self.v4 or self.v6):
            raise RuntimeError("could not resolve any service address")
        self.pf.load(firewall_rules(self.v4, self.v6))

    def lift(self) -> None:
        self.v4.clear()
        self.v6.clear()
        self.pf.flush()


class PfKillSwitchLayer:
    name = "internet"

    def __init__(self):
        self.pf = PfAnchor(KILLSWITCH_ANCHOR)

    def is_applied(self) -> bool:
        return self.pf.loaded()

    def apply(self) -> None:
        if not self.is_applied():
            self.pf.load(killswitch_rules())

    def lift(self) -> None:
        self.pf.flush()
