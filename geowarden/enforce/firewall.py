"""Reject outgoing traffic to resolved service addresses with a dedicated nftables table."""

from __future__ import annotations

import ipaddress
import socket
import subprocess

TABLE = "geowarden"
_SINKHOLES = {"0.0.0.0", "::", "127.0.0.1", "::1"}


def resolve(hostnames: list[str]) -> tuple[set[str], set[str]]:
    v4: set[str] = set()
    v6: set[str] = set()
    for host in hostnames:
        try:
            infos = socket.getaddrinfo(host, 443, proto=socket.IPPROTO_TCP)
        except OSError:
            continue
        for family, _, _, _, sockaddr in infos:
            addr = sockaddr[0].split("%", 1)[0]
            if addr in _SINKHOLES:
                continue
            ip = ipaddress.ip_address(addr)
            if ip.is_loopback or ip.is_unspecified or ip.is_private:
                continue
            (v4 if family == socket.AF_INET else v6).add(addr)
    return v4, v6


def ruleset(v4: set[str], v6: set[str]) -> str:
    def elements(addrs: set[str]) -> str:
        return f" elements = {{ {', '.join(sorted(addrs))} }}" if addrs else ""

    return f"""table inet {TABLE} {{
  set blocked_v4 {{ type ipv4_addr;{elements(v4)} }}
  set blocked_v6 {{ type ipv6_addr;{elements(v6)} }}
  chain output {{
    type filter hook output priority filter; policy accept;
    ip daddr @blocked_v4 counter reject
    ip6 daddr @blocked_v6 counter reject
  }}
  chain forward {{
    type filter hook forward priority filter; policy accept;
    ip daddr @blocked_v4 counter reject
    ip6 daddr @blocked_v6 counter reject
  }}
}}
"""


def _nft(args: list[str], stdin: str | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(["nft", *args], input=stdin, capture_output=True, text=True, timeout=15)


class FirewallLayer:
    name = "firewall"

    def __init__(self, hostnames: list[str]):
        self.hostnames = hostnames
        # Addresses accumulate while blocked; the hosts layer may hide later lookups.
        self.v4: set[str] = set()
        self.v6: set[str] = set()

    def is_applied(self) -> bool:
        return _nft(["list", "table", "inet", TABLE]).returncode == 0

    def apply(self) -> None:
        v4, v6 = resolve(self.hostnames)
        self.v4 |= v4
        self.v6 |= v6
        if not (self.v4 or self.v6):
            raise RuntimeError("could not resolve any service address")
        script = ""
        if self.is_applied():
            script += f"delete table inet {TABLE}\n"
        script += ruleset(self.v4, self.v6)
        res = _nft(["-f", "-"], stdin=script)
        if res.returncode != 0:
            raise RuntimeError(res.stderr.strip() or "nft failed")

    def lift(self) -> None:
        self.v4.clear()
        self.v6.clear()
        if self.is_applied():
            res = _nft(["delete", "table", "inet", TABLE])
            if res.returncode != 0:
                raise RuntimeError(res.stderr.strip() or "nft failed")
