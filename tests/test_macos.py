"""macOS logic that does not need a Mac: parsing, rule text, policy files."""

import os
import plistlib
import tempfile
import unittest

from geowarden import daemon, services, timezones
from geowarden.enforce import pf, processes
from geowarden.enforce.browsers import MacBrowserPolicyLayer

PS_META = """\
  501   1   501 ??       /Applications/Claude.app/Contents/MacOS/Claude
  502 501   501 ??       /Applications/Claude.app/Contents/Frameworks/Claude Helper (Renderer).app/Contents/MacOS/Claude Helper (Renderer)
  610 600   501 ttys003  /Users/me/.local/bin/claude
  700 1     501 ??       /Applications/Google Chrome.app/Contents/MacOS/Google Chrome
"""
PS_ARGS = """\
  501 /Applications/Claude.app/Contents/MacOS/Claude
  502 /Applications/Claude.app/Contents/Frameworks/Claude Helper (Renderer).app/Contents/MacOS/Claude Helper (Renderer) --type=renderer
  610 claude --resume abc
  700 /Applications/Google Chrome.app/Contents/MacOS/Google Chrome
"""


def fake_run(argv):
    if argv[:2] == ["ps", "-axww"] and "pid=,ppid=,uid=,tty=,comm=" in argv:
        return PS_META
    if argv[:2] == ["ps", "-axww"]:
        return PS_ARGS
    if argv[:2] == ["ps", "-E"]:
        return "claude --resume abc TERM_PROGRAM=iTerm.app HOME=/Users/me SHELL=/bin/zsh"
    if argv[0] == "lsof":
        return "p610\nfcwd\nn/Users/me/work\n"
    return ""


class MacProcsTests(unittest.TestCase):
    def test_parse_and_match(self):
        provider = processes.MacProcs(run=fake_run)
        procs = provider.snapshot()
        self.assertEqual(procs[502].exe.split("/")[-1], "Claude Helper (Renderer)")
        self.assertEqual(procs[610].tty, "ttys003")
        self.assertIsNone(procs[501].tty)
        found = processes.find_matching([services.CLAUDE.matches_process], procs)
        self.assertEqual(set(found), {501, 502, 610})  # Chrome untouched

    def test_describe_code_and_desktop(self):
        provider = processes.MacProcs(run=fake_run)
        procs = provider.snapshot()
        code = processes.describe(procs[610], provider)
        self.assertEqual(code["kind"], "claude-code")
        self.assertEqual(code["session_id"], "abc")
        self.assertEqual(code["cwd"], "/Users/me/work")
        self.assertEqual(code["terminal"], "iTerm")
        desktop = processes.describe(procs[501], provider)
        self.assertEqual(desktop["kind"], "claude-desktop")


class PfTests(unittest.TestCase):
    def test_rules(self):
        text = pf.firewall_rules({"1.2.3.4"}, {"2606:4700::1"})
        self.assertIn("table <geowarden_block> persist { 1.2.3.4, 2606:4700::1 }", text)
        self.assertIn("block return out quick to <geowarden_block>", text)
        ks = pf.killswitch_rules()
        self.assertLess(ks.index("user { root, _mdnsresponder }"), ks.index("block return out quick all"))
        self.assertIn("192.168.0.0/16", ks)

    def test_token(self):
        self.assertEqual(pf.parse_token("No ALTQ support in kernel\npf enabled\nToken : 1234567\n"), "1234567")
        self.assertIsNone(pf.parse_token("pfctl: pf already enabled"))


class MiscMacTests(unittest.TestCase):
    def test_xucred(self):
        raw = daemon.XUCRED.pack(0, 501, 1, *([20] + [0] * 15))
        self.assertEqual(daemon.parse_xucred(raw), 501)

    def test_zone_from_localtime(self):
        self.assertEqual(timezones.zone_from_localtime("/var/db/timezone/zoneinfo/Europe/Berlin"), "Europe/Berlin")
        self.assertEqual(timezones.zone_from_localtime("/usr/share/zoneinfo/Asia/Tokyo"), "Asia/Tokyo")
        self.assertIsNone(timezones.zone_from_localtime("/etc/whatever"))

    def test_bundled_tables_used_when_missing(self):
        missing = tempfile.mkdtemp()
        self.assertEqual(timezones.countries.__wrapped__(missing)["DE"], "Germany")
        self.assertIn("Europe/Berlin", timezones.zones_by_country.__wrapped__(missing)["DE"])


class MacBrowserTests(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.apps_dir = os.path.join(self.d, "Applications")
        self.chrome = os.path.join(self.apps_dir, "Google Chrome.app")
        self.edge = os.path.join(self.apps_dir, "Microsoft Edge.app")
        os.makedirs(self.chrome)
        os.makedirs(self.edge)
        self.prefs = os.path.join(self.d, "Managed Preferences")
        os.makedirs(self.prefs)
        # Edge already managed by MDM
        with open(os.path.join(self.prefs, "com.microsoft.Edge.plist"), "wb") as fh:
            plistlib.dump({"HomepageLocation": "https://corp"}, fh)
        self.layer = MacBrowserPolicyLayer(
            ["claude.ai"], apps={self.chrome: "com.google.Chrome", self.edge: "com.microsoft.Edge"},
            prefs_dir=self.prefs, firefox_app=os.path.join(self.apps_dir, "Firefox.app"),
            state_dir=os.path.join(self.d, "state"))

    def test_apply_and_lift(self):
        self.layer.apply()
        chrome_plist = os.path.join(self.prefs, "com.google.Chrome.plist")
        with open(chrome_plist, "rb") as fh:
            self.assertIn("*.claude.ai", plistlib.load(fh)["URLBlocklist"])
        self.assertTrue(self.layer.notes)  # Edge skipped
        self.assertTrue(self.layer.is_applied())
        self.layer.lift()
        self.assertFalse(os.path.exists(chrome_plist))
        with open(os.path.join(self.prefs, "com.microsoft.Edge.plist"), "rb") as fh:
            self.assertEqual(plistlib.load(fh)["HomepageLocation"], "https://corp")
        self.assertFalse(self.layer.is_applied())


if __name__ == "__main__":
    unittest.main()
