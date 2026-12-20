# GeoWarden for Ubuntu and macOS

GeoWarden keeps Claude reachable only from the country and time zone you choose. A root
service checks the country of your public IP and the system time zone on a timer. When either
one doesn't match your rules, it turns on the protection layers you've enabled. When the
location matches again, or you pause protection or stop the service, it removes them.

It covers Claude Code (native and npm installs), Linux builds of Claude Desktop, and the
claude.ai / claude.com / anthropic.com websites.

## Install

```bash
./scripts/build-deb.sh                     # -> dist/geowarden_1.3.0_all.deb
sudo apt install ./dist/geowarden_1.3.0_all.deb
```

The package installs:

| Part | Where |
| --- | --- |
| Service `geowarden.service` (runs `geowardend` as root) | `/lib/systemd/system/` |
| Panel + tray icon, command `geowarden` | `/usr/bin/geowarden`, app menu, autostarts at login |
| Settings | `/etc/geowarden/config.json` |
| Code | `/usr/lib/geowarden/` |

**GeoWarden installs paused** so that it can't cut off a Claude session that's already
running. Open GeoWarden from the app menu, check **Location**, then click the shield to turn
protection on.

The tray icon needs the AppIndicator extension, which Ubuntu's GNOME session enables by default.

## Install on macOS (13 Ventura or later, Apple Silicon or Intel)

Download `GeoWarden-<version>-macos-universal.pkg` from the build and open it. The package
isn't signed with an Apple Developer ID, so the first time you open it, right-click it and
choose **Open**, or allow it under **System Settings → Privacy & Security**. It installs:

| Part | Where |
| --- | --- |
| Menu-bar app (shield icon, panel) | `/Applications/GeoWarden.app`, starts at login |
| Service (`launchd`, root) | `/Library/LaunchDaemons/io.github.geowarden.daemon.plist` |
| Command `geowarden` | `/usr/local/bin/geowarden` |
| Settings, log | `/Library/Application Support/GeoWarden/`, `/Library/Logs/GeoWarden.log` |

On macOS the layers use the platform's own tools:

- **Firewall and kill switch:** pf anchors `com.apple/geowarden` and `com.apple/geowarden-killswitch`,
  so `/etc/pf.conf` is never edited.
- **Hosts:** the `/etc/hosts` change is followed by a DNS cache flush.
- **Browsers:** `/Library/Managed Preferences/<browser>.plist` for Chrome, Chromium, Edge, Brave and
  Vivaldi (a plist that MDM already manages is left alone), and Firefox's `distribution/policies.json`.
- **Time zone:** set with `systemsetup`.

Closed Claude Code sessions reopen in Terminal, or in iTerm if they ran there, and Claude.app is
relaunched.

Uninstall: `sudo "/Library/Application Support/GeoWarden/uninstall.sh"`.

Build it yourself on a Mac: install a universal2 Python from python.org and `pip install pyinstaller`,
then run `PYTHON=/Library/Frameworks/Python.framework/Versions/3.12/bin/python3 macos/build.sh`.
GitHub Actions (`.github/workflows/build.yml`) builds both packages on every push, installs the
macOS package on a real Mac, checks that blocking and unblocking work, and attaches both packages to a
release when you push a `v*` tag.

## Use

- **Overview** shows your public IP, its country, the system time zone and why access is blocked.
  Click the shield to pause or resume protection, and use **Check now** to run a check immediately.
- **Location**: pick the required country. Its time zones come from the system tzdata
  (`zone.tab`). Choose one and click **Set time zone** to change the system clock's zone,
  which also runs a new check. To customise the list, edit it (one IANA name per line) and
  click **Save list**.
- **Settings**: language (English / فارسی), check interval, protection layers, whether to block
  when the IP country can't be determined, and recent activity.

Shield colours: green means the location matches, red means blocked, amber means the IP
country is unavailable or a layer failed, and grey means paused or not checked yet.

Command line:

```bash
geowarden status            # current state
geowarden check             # check now
geowarden pause | resume
geowarden set-country DE
geowarden set-timezone Europe/Berlin
geowarden json              # raw service status
```

Anyone can read the status. Changing settings requires membership of the `sudo`, `admin`,
`wheel` or `geowarden` group.

## Closed sessions come back

Before closing a Claude Code session, GeoWarden records its session ID and folder from
`~/.claude/sessions/<pid>.json`, plus the terminal it ran in. When the location matches again
(green), the tray app reopens them with `claude --resume <id>`: all at once in a single terminal
window, one tab per session (GNOME Terminal and Xfce Terminal; other terminals get a window
per session), and relaunches Claude Desktop if it was open. Sessions that ran
non-interactively (`claude -p`, SDK runs) are not reopened. Each user can only see and reopen
their own sessions. Turn this off under **Settings → Reopen closed Claude sessions**. The tray app
must be running for sessions to reopen; it starts automatically when you log in.

### Resume in the same terminal tab

To get a session back in the tab it was closed in, next to your other tabs, instead of in a new
window, add this line to `~/.bashrc` or `~/.zshrc` and open a new terminal:

```bash
eval "$(geowarden shell-init)"
```

It defines a small `claude` shell function. When GeoWarden closes the session, the tab's shell
claims it, waits (`GeoWarden: … resumes here when the location matches again`), and runs
`claude --resume <id>` in the same tab once the location matches. Press Ctrl+C to stop waiting.
A claimed session isn't reopened again by the tray app. Sessions whose tab was closed still
reopen in a new window as before.

## Protection layers

| Layer | What it does | How it is undone |
| --- | --- | --- |
| Kill switch (off by default) | nftables table `inet geowarden_killswitch` rejecting **all** outgoing and forwarded traffic except loopback, local network ranges and root-owned traffic (the service's own location check, system VPN clients, NetworkManager, DHCP). Existing connections are cut too | table deleted |
| Close apps | Sends SIGTERM (then SIGKILL after 3 s) to Claude Code / Claude Desktop processes on every check while blocked | — |
| Firewall | nftables table `inet geowarden` rejecting resolved Claude addresses | table deleted |
| Hosts | marked block in `/etc/hosts` pointing Claude hosts to `0.0.0.0` / `::0` | block removed, rest of the file untouched |
| Browsers | `geowarden.json` `URLBlocklist` policy for installed Chrome, Chromium, Edge, Brave and Vivaldi; Firefox `policies.json` only if none exists | files removed; Firefox file only if GeoWarden created it |

The country is looked up with [country.is](https://country.is/), falling back to
[ipinfo.io](https://ipinfo.io/). Apps that route traffic differently (for example a
per-app VPN) can appear from a different IP. Firewall addresses are resolved dynamically,
and they may be shared with other sites behind the same CDN.

A VPN client that runs as a normal user (rather than root, or on the router) can't reach its
server while the kill switch is on. If you use one, leave the kill switch off.

## Uninstall

```bash
sudo apt remove geowarden        # stops the service and lifts every rule
sudo apt purge geowarden         # also deletes /etc/geowarden and /var/lib/geowarden
```

If something was ever left behind, run `sudo geowardend --lift` to remove every rule.

## Develop

```bash
python3 -m unittest tests.test_core       # pure-Python tests, no root needed
python3 -m unittest tests.test_same_tab   # same-tab resume (needs bash; zsh optional)
python3 scripts/make_icons.py data/icons  # regenerate icons
```

`GEOWARDEN_SOCKET=/tmp/x.sock` points the panel and CLI at a development service.

Layout: `macos/` (Swift menu-bar app, launchd jobs, installer scripts, `build.sh`),
`geowarden/daemon.py` (service + socket API), `geowarden/enforce/` (layers),
`geowarden/services.py` (what counts as Claude, so you can add services here),
`geowarden/gui/` (GTK panel + tray), `geowarden/locales/` (drop in `xx.json` to add a language).
