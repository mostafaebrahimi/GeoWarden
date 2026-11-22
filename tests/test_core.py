import json
import os
import socket
import tempfile
import threading
import unittest

from geowarden import config, geo, protocol, services, timezones
from geowarden.daemon import Guard, make_server
from geowarden.enforce import firewall, hosts
from geowarden.enforce.browsers import BrowserPolicyLayer, chromium_policy, firefox_policy
from geowarden.i18n import Translator, languages


class FakeLayer:
    def __init__(self, name):
        self.name = name
        self.active = False
        self.applies = 0

    def is_applied(self):
        return self.active

    def apply(self):
        self.active = True
        self.applies += 1

    def lift(self):
        self.active = False


def geo_result(country, ip="203.0.113.5"):
    return lambda: geo.GeoResult(ip=ip, country=country, provider="test",
                                 error=None if country else "offline")


class GuardTests(unittest.TestCase):
    def make(self, country="US", zone="America/New_York", **cfg):
        self.tmp = tempfile.mkdtemp()
        path = os.path.join(self.tmp, "config.json")
        config.save({**config.DEFAULTS, "paused": False, **cfg}, path)
        self.layers = [FakeLayer(n) for n in config.LAYERS]
        return Guard(config_path=path, layers=self.layers, lookup=geo_result(country),
                     zone_getter=lambda: zone, zone_setter=lambda z: None)

    def test_match_lifts_everything(self):
        g = self.make()
        g.check_once()
        self.assertEqual(g.status["state"], "protected")
        self.assertFalse(any(layer.active for layer in self.layers))

    def test_country_mismatch_blocks(self):
        g = self.make(country="BR")
        g.check_once()
        self.assertEqual(g.status["state"], "blocked")
        active = {layer.name for layer in self.layers if layer.active}
        self.assertEqual(active, set(config.LAYERS) - {"internet"})  # kill switch is opt-in
        self.assertEqual(g.status["reasons"][0]["key"], "reason.country")

    def test_killswitch_applies_when_enabled(self):
        g = self.make(country="BR", layers={**config.DEFAULTS["layers"], "internet": True})
        g.check_once()
        self.assertTrue(all(layer.active for layer in self.layers))
        g.lookup = geo_result("US")
        g.check_once()
        self.assertFalse(any(layer.active for layer in self.layers))

    def test_timezone_mismatch_blocks(self):
        g = self.make(zone="Asia/Tokyo")
        g.check_once()
        self.assertEqual(g.status["state"], "blocked")
        self.assertEqual([r["key"] for r in g.status["reasons"]], ["reason.timezone"])

    def test_unknown_country_respects_setting(self):
        g = self.make(country=None)
        g.check_once()
        self.assertEqual(g.status["state"], "unknown")
        g = self.make(country=None, block_when_country_unknown=True)
        g.check_once()
        self.assertEqual(g.status["state"], "blocked")

    def test_disabled_layer_not_applied(self):
        g = self.make(country="DE", layers={"processes": True, "internet": False, "firewall": False,
                                            "hosts": True, "browsers": True})
        g.check_once()
        active = {layer.name for layer in self.layers if layer.active}
        self.assertEqual(active, {"processes", "hosts", "browsers"})

    def test_pause_lifts_and_recovery_lifts(self):
        g = self.make(country="BR")
        g.check_once()
        g.handle("set_paused", {"paused": True})
        g.check_once()
        self.assertEqual(g.status["state"], "paused")
        self.assertFalse(any(layer.active for layer in self.layers))

    def test_paused_still_reports_location(self):
        g = self.make(country="BR", paused=True)
        g.check_once()
        self.assertEqual(g.status["state"], "paused")
        self.assertEqual(g.status["country"], "BR")
        self.assertEqual(g.status["zone"], "America/New_York")
        self.assertTrue(g.status["would_block"])
        self.assertFalse(any(layer.active for layer in self.layers))

    def test_update_config_validates(self):
        g = self.make()
        with self.assertRaises(ValueError):
            g.handle("update_config", {"patch": {"country": "XX"}})
        with self.assertRaises(ValueError):
            g.handle("update_config", {"patch": {"custom_timezones": {"US": ["Not/AZone"]}}})
        with self.assertRaises(ValueError):
            g.handle("update_config", {"patch": {"nope": 1}})
        snap = g.handle("update_config", {"patch": {"country": "de", "interval_seconds": 1}})
        self.assertEqual(snap["config"]["country"], "DE")
        self.assertEqual(snap["config"]["interval_seconds"], config.MIN_INTERVAL)
        self.assertIn("Europe/Berlin", snap["allowed_zones"])
        with open(g.config_path) as fh:
            self.assertEqual(json.load(fh)["country"], "DE")

    def test_custom_zones_override_and_reset(self):
        g = self.make(zone="Asia/Tokyo")
        g.handle("update_config", {"patch": {"custom_timezones": {"US": ["Asia/Tokyo"]}}})
        g.check_once()
        self.assertEqual(g.status["state"], "protected")
        g.handle("update_config", {"patch": {"custom_timezones": {"US": []}}})
        g.check_once()
        self.assertEqual(g.status["state"], "blocked")

    def test_socket_roundtrip(self):
        g = self.make()
        g.check_once()
        sock_path = os.path.join(self.tmp, "s.sock")
        server = make_server(g, sock_path)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            snap = protocol.call("status", path=sock_path)
            self.assertEqual(snap["status"]["state"], "protected")
            with self.assertRaises(protocol.RequestFailed):
                protocol.call("bogus", path=sock_path)
        finally:
            server.shutdown()
            server.server_close()


class HostsTests(unittest.TestCase):
    def test_block_roundtrip_preserves_user_content(self):
        original = "127.0.0.1 localhost\n10.0.0.2 nas\n"
        added = hosts.with_block(original, ["claude.ai"])
        self.assertIn("0.0.0.0 claude.ai", added)
        self.assertEqual(hosts.with_block(added, ["claude.ai"]), added)  # idempotent
        self.assertEqual(hosts.strip_block(added), original)

    def test_layer_on_file(self):
        with tempfile.NamedTemporaryFile("w", delete=False) as fh:
            fh.write("127.0.0.1 localhost")
        layer = hosts.HostsLayer(["claude.ai"], path=fh.name)
        layer.apply()
        self.assertTrue(layer.is_applied())
        layer.lift()
        self.assertFalse(layer.is_applied())
        with open(fh.name) as f:
            self.assertEqual(f.read(), "127.0.0.1 localhost\n")
        os.unlink(fh.name)


class BrowserTests(unittest.TestCase):
    def test_policies(self):
        self.assertIn("*.claude.ai", chromium_policy(["claude.ai"])["URLBlocklist"])
        self.assertIn("*://*.claude.ai/*", firefox_policy(["claude.ai"])["policies"]["WebsiteFilter"]["Block"])

    def test_firefox_foreign_policy_untouched(self):
        d = tempfile.mkdtemp()
        chrome = os.path.join(d, "chrome")
        os.makedirs(chrome)
        ff = os.path.join(d, "firefox", "policies.json")
        os.makedirs(os.path.dirname(ff))
        with open(ff, "w") as fh:
            fh.write('{"policies": {"DisableTelemetry": true}}')
        layer = BrowserPolicyLayer(["claude.ai"], chromium_dirs={chrome: ()}, firefox_policy_path=ff,
                                   firefox_marker=os.path.join(d, "marker"))
        layer.apply()
        self.assertTrue(os.path.exists(os.path.join(chrome, "geowarden.json")))
        self.assertTrue(layer.notes)
        layer.lift()
        self.assertFalse(os.path.exists(os.path.join(chrome, "geowarden.json")))
        with open(ff) as fh:
            self.assertIn("DisableTelemetry", fh.read())

    def test_firefox_owned_policy_removed(self):
        d = tempfile.mkdtemp()
        ff = os.path.join(d, "firefox", "policies.json")
        os.makedirs(os.path.dirname(ff))
        layer = BrowserPolicyLayer(["claude.ai"], chromium_dirs={}, firefox_policy_path=ff,
                                   firefox_marker=os.path.join(d, "marker"))
        layer.apply()
        self.assertTrue(os.path.exists(ff))
        layer.lift()
        self.assertFalse(os.path.exists(ff))


class MiscTests(unittest.TestCase):
    def test_process_matching(self):
        m = services.CLAUDE.matches_process
        self.assertTrue(m("/home/u/.local/share/claude/versions/2.1.0", ["claude"]))
        self.assertTrue(m("/usr/bin/node", ["node", "/usr/lib/node_modules/@anthropic-ai/claude-code/cli.js"]))
        self.assertTrue(m("/usr/lib/claude-desktop/electron", ["/usr/lib/claude-desktop/electron"]))
        self.assertFalse(m("/usr/bin/node", ["node", "server.js"]))
        self.assertFalse(m("/usr/bin/vim", ["vim", "claude.txt"]))

    def test_timezone_data(self):
        self.assertEqual(timezones.countries()["DE"], "Germany")
        self.assertIn("America/New_York", timezones.default_zones("US"))
        self.assertTrue(timezones.zone_allowed("America/New_York", ["America/New_York"]))
        if timezones.is_valid_zone("US/Eastern"):  # aliases ship in tzdata-legacy on 24.04+
            self.assertTrue(timezones.zone_allowed("US/Eastern", ["America/New_York"]))
        self.assertFalse(timezones.is_valid_zone("../etc/passwd"))

    def test_killswitch_off_by_default_and_ruleset(self):
        from geowarden.enforce import internet
        self.assertFalse(config.DEFAULTS["layers"]["internet"])
        # an older config without the key must not silently enable the kill switch
        self.assertFalse(config.validate({"layers": {"firewall": True}})["layers"]["internet"])
        text = internet.ruleset()
        self.assertIn("meta skuid 0 accept", text)
        self.assertIn("192.168.0.0/16", text)
        self.assertLess(text.index("skuid 0 accept"), text.index("reject"))

    def test_firewall_ruleset_text(self):
        text = firewall.ruleset({"1.2.3.4"}, set())
        self.assertIn("elements = { 1.2.3.4 }", text)
        self.assertIn("hook output", text)

    def test_geo_fallback(self):
        def bad(_t):
            raise OSError("down")

        def good(_t):
            return geo.GeoResult(ip="1.1.1.1", country="us", provider="x")

        self.assertEqual(geo.lookup(providers=(bad, good)).country, "US")
        self.assertIsNone(geo.lookup(providers=(bad,)).country)

    def test_locales_complete(self):
        en = Translator("en")
        for code in languages():
            path = os.path.join(os.path.dirname(config.__file__), "locales", f"{code}.json")
            with open(path, encoding="utf-8") as fh:
                keys = set(json.load(fh)["messages"])
            with open(os.path.join(os.path.dirname(path), "en.json"), encoding="utf-8") as fh:
                self.assertEqual(keys, set(json.load(fh)["messages"]), code)
        self.assertEqual(en("reason.country", actual="BR", expected="US"), "IP country BR is not US")


if __name__ == "__main__":
    unittest.main()
