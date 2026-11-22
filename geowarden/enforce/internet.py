"""Kill switch: cut all internet access (not just Claude) while the location does not match.

What still works while it is on:
  * loopback and the local network (router, LAN devices, Docker/VM bridges),
  * traffic from root, so the service can keep checking the IP country, and
    system-level VPN clients, NetworkManager and DHCP can reconnect.
Everything else, from every user, every app and forwarded containers, is rejected,
including connections that were already open.
"""

from __future__ import annotations

import subprocess

TABLE = "geowarden_killswitch"

LOCAL_V4 = ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "169.254.0.0/16",
            "224.0.0.0/4", "255.255.255.255")
LOCAL_V6 = ("fe80::/10", "fc00::/7", "ff00::/8")


def ruleset() -> str:
    v4 = ", ".join(LOCAL_V4)
    v6 = ", ".join(LOCAL_V6)
    return f"""table inet {TABLE} {{
  chain output {{
    type filter hook output priority filter - 10; policy accept;
    oifname "lo" accept
    ip daddr {{ {v4} }} accept
    ip6 daddr {{ {v6} }} accept
    meta skuid 0 accept
    counter reject with icmpx type admin-prohibited
  }}
  chain forward {{
    type filter hook forward priority filter - 10; policy accept;
    ip daddr {{ {v4} }} accept
    ip6 daddr {{ {v6} }} accept
    counter reject with icmpx type admin-prohibited
  }}
}}
"""


def _nft(args: list[str], stdin: str | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(["nft", *args], input=stdin, capture_output=True, text=True, timeout=15)


class InternetKillSwitchLayer:
    name = "internet"

    def is_applied(self) -> bool:
        return _nft(["list", "table", "inet", TABLE]).returncode == 0

    def apply(self) -> None:
        if self.is_applied():
            return
        res = _nft(["-f", "-"], stdin=ruleset())
        if res.returncode != 0:
            raise RuntimeError(res.stderr.strip() or "nft failed")

    def lift(self) -> None:
        if self.is_applied():
            res = _nft(["delete", "table", "inet", TABLE])
            if res.returncode != 0:
                raise RuntimeError(res.stderr.strip() or "nft failed")
