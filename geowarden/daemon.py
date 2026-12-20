"""The root service: runs the location check on a timer and applies or lifts protection layers."""

from __future__ import annotations

import argparse
import collections
import grp
import json
import logging
import os
import pwd
import signal
import socket
import socketserver
import struct
import sys
import threading
import time

from . import CONFIG_PATH, IS_MAC, SOCKET_PATH, STATE_DIR, __version__
from . import config as config_mod
from . import geo, services, timezones
from .closed_sessions import ClosedSessions
from .enforce import BrowserPolicyLayer, FirewallLayer, HostsLayer, InternetKillSwitchLayer, ProcessLayer

log = logging.getLogger("geowardend")

ADMIN_GROUPS = ("sudo", "admin", "wheel", "geowarden")
MUTATING = {"set_paused", "update_config", "set_timezone"}


def default_layers() -> list:
    hosts = services.all_hosts()
    if IS_MAC:
        from .enforce.browsers import MacBrowserPolicyLayer
        from .enforce.pf import PfFirewallLayer, PfKillSwitchLayer
        return [
            ProcessLayer([s.matches_process for s in services.SUPPORTED if s.matches_process]),
            PfKillSwitchLayer(),
            PfFirewallLayer(hosts),  # resolve before the hosts layer sinkholes the names
            HostsLayer(hosts),
            MacBrowserPolicyLayer(services.all_url_patterns()),
        ]
    return [
        ProcessLayer([s.matches_process for s in services.SUPPORTED if s.matches_process]),
        InternetKillSwitchLayer(),
        FirewallLayer(hosts),  # resolve before the hosts layer sinkholes the names
        HostsLayer(hosts),
        BrowserPolicyLayer(services.all_url_patterns()),
    ]


class Guard:
    def __init__(
        self,
        config_path: str = CONFIG_PATH,
        layers: list | None = None,
        lookup=geo.lookup,
        zone_getter=timezones.current_zone,
        zone_setter=timezones.set_zone,
    ):
        self.config_path = config_path
        self.cfg = config_mod.load(config_path)
        self.layers = layers if layers is not None else default_layers()
        self.lookup = lookup
        self.zone_getter = zone_getter
        self.zone_setter = zone_setter
        self.lock = threading.RLock()
        self.wake = threading.Event()
        self.stopping = threading.Event()
        self.activity: collections.deque = collections.deque(maxlen=100)
        self.applied: set[str] = set()
        # Apps closed while blocked: resumed by the terminal's own shell, or else reopened
        # by the owner's tray app once allowed again.
        self.sessions = ClosedSessions(os.path.join(STATE_DIR, "closed-sessions.json"))
        for layer in self.layers:
            if hasattr(layer, "recorder"):
                layer.recorder = self.sessions.remember
        self.status: dict = {"state": "starting", "reasons": [], "ip": None, "country": None,
                             "provider": None, "zone": None, "last_check": None, "errors": []}
        self._was_blocked: bool | None = None

    # ----- activity -------------------------------------------------------
    def note(self, key: str, level: str = "info", **args) -> None:
        entry = {"ts": time.time(), "level": level, "key": key, "args": args}
        self.activity.appendleft(entry)
        getattr(log, "warning" if level != "info" else "info")("%s %s", key, args)

    # ----- the check ------------------------------------------------------
    def evaluate(self, country: str | None, zone: str) -> tuple[bool, list[dict]]:
        cfg = self.cfg
        reasons: list[dict] = []
        if country is None:
            if cfg["block_when_country_unknown"]:
                reasons.append({"key": "reason.unknown", "args": {}})
        elif country != cfg["country"]:
            reasons.append({"key": "reason.country", "args": {"actual": country, "expected": cfg["country"]}})
        if not timezones.zone_allowed(zone, timezones.allowed_zones(cfg)):
            reasons.append({"key": "reason.timezone", "args": {"zone": zone, "expected": cfg["country"]}})
        return bool(reasons), reasons

    def check_once(self) -> None:
        # Look up the location even while paused so the panel always shows real data.
        result = self.lookup()
        zone = self.zone_getter()
        with self.lock:
            if self.cfg["paused"]:
                blocked, reasons = self.evaluate(result.country, zone)
                errors = self._lift_all()
                self._was_blocked = None
                # Reasons are kept so the panel can say what *would* be blocked.
                self.status.update(state="paused", reasons=reasons, ip=result.ip, country=result.country,
                                   provider=result.provider, zone=zone, last_check=time.time(),
                                   blocked=False, would_block=blocked, errors=errors)
                self._save_applied()
                return

        with self.lock:
            if result.country is None and result.error:
                self.note("activity.geo_failed", "warning", error=result.error[:200])
            blocked, reasons = self.evaluate(result.country, zone)
            errors: list[str] = []
            if blocked:
                errors = self._apply_enabled()
                if self._was_blocked is not True:
                    self.note("activity.blocked", "warning",
                              reasons=", ".join(r["key"].split(".")[1] for r in reasons))
                state = "attention" if errors else "blocked"
            else:
                errors = self._lift_all()
                if self._was_blocked:
                    self.note("activity.cleared")
                if errors:
                    state = "attention"
                elif result.country is None:
                    state = "unknown"
                else:
                    state = "protected"
            self._was_blocked = blocked
            self.status.update(state=state, reasons=reasons, ip=result.ip, country=result.country,
                               provider=result.provider, zone=zone, last_check=time.time(),
                               blocked=blocked, would_block=blocked, errors=errors)
            self._save_applied()

    def _apply_enabled(self) -> list[str]:
        errors = []
        for layer in self.layers:
            enabled = self.cfg["layers"].get(layer.name, config_mod.DEFAULTS["layers"].get(layer.name, False))
            try:
                if enabled:
                    layer.apply()
                    self.applied.add(layer.name)
                    for msg in getattr(layer, "notes", []) or []:
                        self.note("activity.layer_note", "warning", layer=layer.name, note=msg)
                    if getattr(layer, "last_closed", 0):
                        self.note("activity.closed_processes", count=layer.last_closed)
                elif layer.name in self.applied or layer.is_applied():
                    layer.lift()
                    self.applied.discard(layer.name)
            except Exception as exc:
                errors.append(f"{layer.name}: {exc}")
                self.note("activity.layer_failed", "error", layer=layer.name, error=str(exc)[:300])
        return errors

    def _lift_all(self) -> list[str]:
        errors = []
        for layer in reversed(self.layers):
            try:
                if layer.name in self.applied or layer.is_applied():
                    layer.lift()
                self.applied.discard(layer.name)
            except Exception as exc:
                errors.append(f"{layer.name}: {exc}")
                self.note("activity.layer_failed", "error", layer=layer.name, error=str(exc)[:300])
        return errors

    def _save_applied(self) -> None:
        try:
            os.makedirs(STATE_DIR, exist_ok=True)
            with open(os.path.join(STATE_DIR, "applied.json"), "w", encoding="utf-8") as fh:
                json.dump(sorted(self.applied), fh)
        except OSError:
            pass

    # ----- loop -----------------------------------------------------------
    def run(self) -> None:
        self.note("activity.started")
        with self.lock:
            # Start from a clean slate so the firewall can resolve real addresses
            # even if a crash left the hosts sinkhole in place.
            self._lift_all()
        while not self.stopping.is_set():
            try:
                self.check_once()
            except Exception as exc:  # keep the service alive no matter what
                log.exception("check failed")
                self.note("activity.layer_failed", "error", layer="check", error=str(exc)[:300])
            with self.lock:
                interval = self.cfg["interval_seconds"]
            self.wake.wait(timeout=interval)
            self.wake.clear()

    def shutdown(self) -> None:
        self.stopping.set()
        self.wake.set()
        with self.lock:
            self._lift_all()
            self._save_applied()
        self.note("activity.stopped")

    # ----- commands -------------------------------------------------------
    def snapshot(self, uid: int | None = None) -> dict:
        with self.lock:
            return {
                # Only the caller's own closed sessions: folders and ids are private.
                "closed": self.sessions.for_uid(uid),
                "version": __version__,
                "config": json.loads(json.dumps(self.cfg)),
                "status": dict(self.status),
                "allowed_zones": timezones.allowed_zones(self.cfg),
                "applied": sorted(self.applied),
                "services": [s.name for s in services.SUPPORTED],
                "activity": list(self.activity)[:50],
            }

    def _persist(self, new_cfg: dict) -> None:
        config_mod.save(new_cfg, self.config_path)
        self.cfg = config_mod.validate(new_cfg)

    def handle(self, command: str, params: dict, uid: int | None = None) -> dict:
        if command == "status":
            return self.snapshot(uid)
        if command == "forget_closed":
            # Owners acknowledge sessions they reopened (or dismissed).
            ids = set(params.get("ids") or [])
            self.sessions.forget(uid, ids)
            if ids:
                self.note("activity.reopened", count=len(ids))
            return {}
        if command == "claim_closed":
            # A terminal's shell takes back the session closed in it, to resume it right there.
            if not self.cfg["reopen_closed_sessions"]:
                return {"record": None}
            record = self.sessions.claim(uid, str(params.get("tty") or ""))
            if record:
                self.note("activity.reopened", count=1)
            return {"record": record}
        if command == "check":
            self.wake.set()
            return {}
        if command == "set_paused":
            with self.lock:
                cfg = dict(self.cfg, paused=bool(params.get("paused")))
                self._persist(cfg)
                self.note("activity.paused" if cfg["paused"] else "activity.resumed")
            self.wake.set()
            return self.snapshot(uid)
        if command == "update_config":
            patch = params.get("patch") or {}
            if not isinstance(patch, dict):
                raise ValueError("patch must be an object")
            with self.lock:
                cfg = json.loads(json.dumps(self.cfg))
                for key, value in patch.items():
                    if key not in config_mod.DEFAULTS:
                        raise ValueError(f"unknown setting: {key}")
                    if key == "layers":
                        cfg["layers"].update(value)
                    elif key == "custom_timezones":
                        for code, zones in value.items():
                            bad = [z for z in (zones or []) if not timezones.is_valid_zone(z)]
                            if bad:
                                raise ValueError("unknown time zones: " + ", ".join(bad))
                            if zones:
                                cfg["custom_timezones"][code.upper()] = zones
                            else:
                                cfg["custom_timezones"].pop(code.upper(), None)
                    else:
                        cfg[key] = value
                cfg["country"] = str(cfg["country"]).upper()
                if cfg["country"] not in timezones.countries():
                    raise ValueError(f"unknown country: {cfg['country']}")
                self._persist(cfg)
                self.note("activity.config_changed")
            self.wake.set()
            return self.snapshot(uid)
        if command == "set_timezone":
            zone = str(params.get("zone", ""))
            self.zone_setter(zone)
            self.note("activity.timezone_set", zone=zone)
            self.wake.set()
            return {}
        raise ValueError(f"unknown command: {command}")


# ----- socket server -------------------------------------------------------
# macOS: getsockopt(SOL_LOCAL, LOCAL_PEERCRED) -> struct xucred
SOL_LOCAL = 0
LOCAL_PEERCRED = 0x001
XUCRED = struct.Struct("=IIh2x16I")  # cr_version, cr_uid, cr_ngroups, pad, cr_groups[16]


def parse_xucred(raw: bytes) -> int:
    _version, uid, _ngroups, *_groups = XUCRED.unpack(raw[:XUCRED.size])
    return uid


def peer_uid(sock: socket.socket) -> int:
    if IS_MAC:
        return parse_xucred(sock.getsockopt(SOL_LOCAL, LOCAL_PEERCRED, XUCRED.size))
    creds = sock.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i"))
    _pid, uid, _gid = struct.unpack("3i", creds)
    return uid


def is_admin(uid: int) -> bool:
    if uid == 0:
        return True
    try:
        user = pwd.getpwuid(uid)
    except KeyError:
        return False
    gids = set(os.getgrouplist(user.pw_name, user.pw_gid))
    for name in ADMIN_GROUPS:
        try:
            if grp.getgrnam(name).gr_gid in gids:
                return True
        except KeyError:
            continue
    return False


def make_server(guard: Guard, path: str) -> socketserver.ThreadingUnixStreamServer:
    class Handler(socketserver.StreamRequestHandler):
        def handle(self):
            line = self.rfile.readline(256 * 1024)
            try:
                req = json.loads(line or b"{}")
                command = str(req.get("command", ""))
                params = req.get("params") or {}
                uid = peer_uid(self.request)
                if command in MUTATING and not is_admin(uid):
                    reply = {"ok": False, "code": "permission", "error": "administrator rights required"}
                else:
                    reply = {"ok": True, "result": guard.handle(command, params, uid)}
            except Exception as exc:
                reply = {"ok": False, "code": "error", "error": str(exc)}
            self.wfile.write((json.dumps(reply, ensure_ascii=False) + "\n").encode("utf-8"))

    if os.path.exists(path):
        os.unlink(path)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    server = socketserver.ThreadingUnixStreamServer(path, Handler)
    server.daemon_threads = True
    os.chmod(path, 0o666)  # anyone may read status; changes are checked per peer above
    return server


def lift_everything() -> int:
    """Remove every rule GeoWarden could have left behind (used by package removal)."""
    failures = 0
    for layer in default_layers():
        try:
            layer.lift()
        except Exception as exc:
            print(f"geowardend: could not lift {layer.name}: {exc}", file=sys.stderr)
            failures += 1
    return 1 if failures else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="geowardend", description="GeoWarden protection service")
    parser.add_argument("--socket", default=SOCKET_PATH)
    parser.add_argument("--config", default=CONFIG_PATH)
    parser.add_argument("--lift", action="store_true", help="remove all protection rules and exit")
    parser.add_argument("--version", action="version", version=__version__)
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    if os.geteuid() != 0:
        print("geowardend must run as root", file=sys.stderr)
        return 2
    if args.lift:
        return lift_everything()

    guard = Guard(config_path=args.config)
    if not os.path.exists(args.config):
        config_mod.save(guard.cfg, args.config)
    server = make_server(guard, args.socket)
    threading.Thread(target=server.serve_forever, name="socket", daemon=True).start()

    def on_signal(signum, _frame):
        log.info("signal %s, shutting down", signum)
        guard.stopping.set()
        guard.wake.set()

    signal.signal(signal.SIGTERM, on_signal)
    signal.signal(signal.SIGINT, on_signal)
    try:
        guard.run()
    finally:
        server.shutdown()
        guard.shutdown()
        try:
            os.unlink(args.socket)
        except OSError:
            pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
