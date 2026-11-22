"""Managed browser policies that block service URLs.

Chromium-family browsers merge every JSON file in their managed policy directory,
so GeoWarden owns a single file there. Firefox reads exactly one policies.json,
so it is written only if no other policy file exists, and removed only if
GeoWarden wrote it (tracked with a marker file under /var/lib/geowarden).
"""

from __future__ import annotations

import json
import os
import plistlib
import shutil

from .. import STATE_DIR

POLICY_FILE = "geowarden.json"

# managed-policy directory -> executables whose presence means the browser is installed
CHROMIUM_DIRS = {
    "/etc/opt/chrome/policies/managed": ("google-chrome", "google-chrome-stable", "google-chrome-beta"),
    "/etc/chromium/policies/managed": ("chromium", "chromium-browser"),
    "/etc/chromium-browser/policies/managed": ("chromium-browser",),
    "/etc/opt/edge/policies/managed": ("microsoft-edge", "microsoft-edge-stable"),
    "/etc/brave/policies/managed": ("brave-browser", "brave"),
    "/etc/opt/vivaldi/policies/managed": ("vivaldi", "vivaldi-stable"),
}
FIREFOX_BINARIES = ("firefox", "firefox-esr")

FIREFOX_POLICY = "/etc/firefox/policies/policies.json"
FIREFOX_OWNED_MARKER = os.path.join(STATE_DIR, "firefox-policy-owned")


def chromium_policy(patterns: list[str]) -> dict:
    return {"URLBlocklist": [p for pat in patterns for p in (pat, f"*.{pat}")]}


def firefox_policy(patterns: list[str]) -> dict:
    blocked = []
    for pat in patterns:
        blocked += [f"*://{pat}/*", f"*://*.{pat}/*"]
    return {"policies": {"WebsiteFilter": {"Block": blocked}}}


def _write_json(path: str, data: dict) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=2)
        fh.write("\n")
    os.chmod(tmp, 0o644)
    os.replace(tmp, path)


def _installed(binaries) -> bool:
    return any(shutil.which(b, path=os.environ.get("PATH", "") + ":/snap/bin") for b in binaries)


class BrowserPolicyLayer:
    name = "browsers"

    def __init__(
        self,
        patterns: list[str],
        chromium_dirs=CHROMIUM_DIRS,
        firefox_policy_path=FIREFOX_POLICY,
        firefox_marker=FIREFOX_OWNED_MARKER,
    ):
        self.patterns = patterns
        self.chromium_dirs = chromium_dirs
        self.firefox_path = firefox_policy_path
        self.firefox_marker = firefox_marker
        self.notes: list[str] = []

    def _firefox_ours(self) -> bool:
        return os.path.exists(self.firefox_marker) and os.path.exists(self.firefox_path)

    def is_applied(self) -> bool:
        return any(os.path.exists(os.path.join(d, POLICY_FILE)) for d in self.chromium_dirs) or self._firefox_ours()

    def apply(self) -> None:
        self.notes = []
        policy = chromium_policy(self.patterns)
        for directory, binaries in self.chromium_dirs.items():
            if _installed(binaries) or os.path.isdir(directory):
                _write_json(os.path.join(directory, POLICY_FILE), policy)
        if not (_installed(FIREFOX_BINARIES) or os.path.isdir(os.path.dirname(self.firefox_path))):
            return
        if os.path.exists(self.firefox_path) and not self._firefox_ours():
            self.notes.append(f"Firefox: {self.firefox_path} is managed by someone else; left unchanged")
        else:
            os.makedirs(os.path.dirname(self.firefox_marker), exist_ok=True)
            with open(self.firefox_marker, "w", encoding="utf-8") as fh:
                fh.write(self.firefox_path + "\n")
            _write_json(self.firefox_path, firefox_policy(self.patterns))

    def lift(self) -> None:
        for directory in self.chromium_dirs:
            path = os.path.join(directory, POLICY_FILE)
            if os.path.exists(path):
                os.unlink(path)
        if self._firefox_ours():
            os.unlink(self.firefox_path)
        if os.path.exists(self.firefox_marker):
            os.unlink(self.firefox_marker)


# ----- macOS ---------------------------------------------------------------
MANAGED_PREFS = "/Library/Managed Preferences"
# app bundle -> preferences domain that browser reads policies from
MAC_CHROMIUM = {
    "/Applications/Google Chrome.app": "com.google.Chrome",
    "/Applications/Chromium.app": "org.chromium.Chromium",
    "/Applications/Microsoft Edge.app": "com.microsoft.Edge",
    "/Applications/Brave Browser.app": "com.brave.Browser",
    "/Applications/Vivaldi.app": "com.vivaldi.Vivaldi",
}
MAC_FIREFOX_APP = "/Applications/Firefox.app"


class MacBrowserPolicyLayer:
    """Writes URLBlocklist into /Library/Managed Preferences/<domain>.plist.

    A plist that already exists there belongs to MDM or an admin and is left alone;
    GeoWarden only ever removes files it created (tracked by marker files).
    """

    name = "browsers"

    def __init__(self, patterns: list[str], apps=None, prefs_dir=MANAGED_PREFS,
                 firefox_app=MAC_FIREFOX_APP, state_dir=STATE_DIR):
        self.patterns = patterns
        self.apps = MAC_CHROMIUM if apps is None else apps
        self.prefs_dir = prefs_dir
        self.firefox_policy = os.path.join(firefox_app, "Contents", "Resources", "distribution", "policies.json")
        self.firefox_app = firefox_app
        self.state_dir = state_dir
        self.notes: list[str] = []

    def _marker(self, key: str) -> str:
        return os.path.join(self.state_dir, f"browser-owned-{key}")

    def _owned(self) -> list[tuple[str, str]]:
        """(marker, policy file) pairs GeoWarden created."""
        out = []
        for domain in list(self.apps.values()) + ["firefox"]:
            marker = self._marker(domain)
            if os.path.exists(marker):
                with open(marker, encoding="utf-8") as fh:
                    out.append((marker, fh.read().strip()))
        return out

    def _claim(self, key: str, path: str) -> None:
        os.makedirs(self.state_dir, exist_ok=True)
        with open(self._marker(key), "w", encoding="utf-8") as fh:
            fh.write(path)

    def is_applied(self) -> bool:
        return any(os.path.exists(path) for _m, path in self._owned())

    def apply(self) -> None:
        self.notes = []
        blocklist = chromium_policy(self.patterns)["URLBlocklist"]
        for app, domain in self.apps.items():
            if not os.path.isdir(app):
                continue
            path = os.path.join(self.prefs_dir, f"{domain}.plist")
            if os.path.exists(path) and not os.path.exists(self._marker(domain)):
                self.notes.append(f"{domain}: managed by someone else; left unchanged")
                continue
            os.makedirs(self.prefs_dir, exist_ok=True)
            self._claim(domain, path)
            with open(path, "wb") as fh:
                plistlib.dump({"URLBlocklist": blocklist}, fh)
            os.chmod(path, 0o644)
        if os.path.isdir(self.firefox_app):
            path = self.firefox_policy
            if os.path.exists(path) and not os.path.exists(self._marker("firefox")):
                self.notes.append("Firefox: policies.json is managed by someone else; left unchanged")
            else:
                self._claim("firefox", path)
                _write_json(path, firefox_policy(self.patterns))

    def lift(self) -> None:
        for marker, path in self._owned():
            if path and os.path.exists(path):
                os.unlink(path)
            os.unlink(marker)
