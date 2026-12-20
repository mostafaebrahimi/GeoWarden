"""`geowarden` command: opens the panel, or controls the service from a terminal."""

from __future__ import annotations

import argparse
import datetime
import json
import sys

from . import __version__, protocol
from .i18n import Translator


def _print_status(snap: dict, t: Translator) -> None:
    st, cfg = snap["status"], snap["config"]
    print(f"{t('app.title')} {snap['version']}")
    print(f"  state:          {t('state.' + st['state'])}")
    print(f"  {t('overview.public_ip')}:      {st.get('ip') or '-'}")
    print(f"  {t('overview.ip_country')}:     {st.get('country') or t('overview.unavailable')}")
    print(f"  {t('overview.timezone')}: {st.get('zone') or '-'}")
    print(f"  {t('overview.required')}: {cfg['country']}")
    if st.get("last_check"):
        print(f"  {t('overview.last_check')}:     {datetime.datetime.fromtimestamp(st['last_check']):%H:%M:%S}")
    for reason in st.get("reasons", []):
        print(f"  ! {t(reason['key'], **reason['args'])}")
    for err in st.get("errors", []):
        print(f"  ! {err}")
    print(f"  layers applied: {', '.join(snap['applied']) or 'none'}")


def _await_resume(tty: str) -> int:
    from .shell.resumer import SameTabResumer
    try:
        session = SameTabResumer().run(tty)
    except KeyboardInterrupt:
        return 130
    if session is None:
        return 1
    print(session)
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="geowarden", description="GeoWarden for Ubuntu")
    parser.add_argument("--version", action="version", version=__version__)
    sub = parser.add_subparsers(dest="cmd")
    sub.add_parser("gui", help="open the panel and tray icon (default)")
    sub.add_parser("tray", help="start hidden in the tray")
    sub.add_parser("status", help="show the current state")
    sub.add_parser("check", help="run a check now")
    sub.add_parser("pause", help="pause protection")
    sub.add_parser("resume", help="resume protection")
    sub.add_parser("json", help="dump the raw service status as JSON")
    p_country = sub.add_parser("set-country", help="set the required country (ISO code)")
    p_country.add_argument("code")
    p_tz = sub.add_parser("set-timezone", help="set the system time zone")
    p_tz.add_argument("zone")
    sub.add_parser("shell-init", help="print the bash/zsh function that resumes closed sessions in place; "
                                      "add  eval \"$(geowarden shell-init)\"  to ~/.bashrc or ~/.zshrc")
    p_await = sub.add_parser("await-resume", help="used by the shell function: wait to resume a session "
                                                  "GeoWarden closed on this terminal")
    p_await.add_argument("--tty", required=True)
    args = parser.parse_args(argv)

    if args.cmd == "shell-init":
        from .shell import snippet
        print(snippet.text(), end="")
        return 0
    if args.cmd == "await-resume":
        return _await_resume(args.tty)

    if args.cmd in (None, "gui", "tray"):
        if sys.platform == "darwin":
            import subprocess
            return subprocess.call(["open", "-a", "GeoWarden"])
        from .gui.app import run
        return run(start_hidden=args.cmd == "tray")

    t = Translator("en")
    try:
        if args.cmd == "status":
            _print_status(protocol.call("status"), t)
        elif args.cmd == "json":
            print(json.dumps(protocol.call("status"), indent=2, ensure_ascii=False))
        elif args.cmd == "check":
            protocol.call("check")
            print("check requested")
        elif args.cmd in ("pause", "resume"):
            protocol.call("set_paused", paused=args.cmd == "pause")
            print(t("activity.paused" if args.cmd == "pause" else "activity.resumed"))
        elif args.cmd == "set-country":
            protocol.call("update_config", patch={"country": args.code.upper()})
            print(f"required country: {args.code.upper()}")
        elif args.cmd == "set-timezone":
            protocol.call("set_timezone", zone=args.zone, timeout=20)
            print(t("activity.timezone_set", zone=args.zone))
    except protocol.ServiceUnavailable:
        print(t("error.offline"), file=sys.stderr)
        return 1
    except protocol.RequestFailed as exc:
        print(t("error.permission") if exc.code == "permission" else t("error.generic", message=exc), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
