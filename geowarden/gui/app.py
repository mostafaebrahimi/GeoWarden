"""GTK 3 panel plus a status-area (AppIndicator) icon. Talks to geowardend over its socket."""

from __future__ import annotations

import datetime
import os
import threading

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("GdkPixbuf", "2.0")
from gi.repository import GdkPixbuf, Gio, GLib, Gtk  # noqa: E402

from .. import APP_ID, protocol, timezones  # noqa: E402
from ..i18n import Translator, languages  # noqa: E402
from . import reopen  # noqa: E402

Indicator = None
for _name in ("AyatanaAppIndicator3", "AppIndicator3"):
    try:
        gi.require_version(_name, "0.1")
        Indicator = getattr(__import__("gi.repository", fromlist=[_name]), _name)
        break
    except (ValueError, ImportError):
        continue

POLL_MS = 2000


def icon_dir() -> str:
    for candidate in (
        "/usr/share/geowarden/icons",
        os.path.join(os.path.dirname(__file__), "..", "..", "data", "icons"),
    ):
        if os.path.isdir(candidate):
            return os.path.abspath(candidate)
    return ""


def icon_path(state: str) -> str:
    return os.path.join(icon_dir(), f"geowarden-{state}.svg")


CSS = b"""
.gw-state { font-size: 17px; font-weight: bold; }
.gw-hint { opacity: 0.7; }
.gw-key { opacity: 0.7; }
.gw-reason { color: #d64541; }
.gw-protected { color: #2e9e5b; }
.gw-blocked { color: #d64541; }
.gw-attention, .gw-unknown { color: #c98510; }
.gw-paused, .gw-starting, .gw-offline { color: #8a9099; }
.gw-shield { padding: 6px; border-radius: 16px; }
"""


def run_async(fn, on_done=None, on_error=None):
    def worker():
        try:
            result = fn()
        except Exception as exc:  # report on the UI thread
            if on_error:
                GLib.idle_add(on_error, exc)
            return
        if on_done:
            GLib.idle_add(on_done, result)

    threading.Thread(target=worker, daemon=True).start()


class Panel(Gtk.ApplicationWindow):
    def __init__(self, app: "WardenApp"):
        super().__init__(application=app)
        self.app = app
        self.t = app.t
        self.set_default_size(460, 600)
        if os.path.exists(icon_path("protected")):
            self.set_icon_from_file(icon_path("protected"))
        self.connect("delete-event", self._on_delete)
        self._updating = False
        self._seen: dict = {}
        self.build()

    # ----- construction ---------------------------------------------------
    def build(self) -> None:
        t = self.t
        for child in self.get_children():
            self.remove(child)
        self._seen = {}
        Gtk.Widget.set_default_direction(Gtk.TextDirection.RTL if t.rtl else Gtk.TextDirection.LTR)

        if not hasattr(self, "header"):
            self.header = Gtk.HeaderBar(show_close_button=True)
            self.set_titlebar(self.header)
        header = self.header
        header.set_title(t("app.title"))

        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.infobar = Gtk.InfoBar(message_type=Gtk.MessageType.ERROR, show_close_button=True, revealed=False)
        self.infobar.connect("response", lambda bar, _r: bar.set_revealed(False))
        self.info_label = Gtk.Label(wrap=True, xalign=0)
        self.infobar.get_content_area().add(self.info_label)
        root.pack_start(self.infobar, False, False, 0)

        stack = Gtk.Stack(transition_type=Gtk.StackTransitionType.CROSSFADE)
        stack.add_titled(self._overview(), "overview", t("tab.overview"))
        stack.add_titled(self._location(), "location", t("tab.location"))
        stack.add_titled(self._settings(), "settings", t("tab.settings"))
        switcher = Gtk.StackSwitcher(stack=stack)
        switcher.show()
        header.set_custom_title(switcher)
        root.pack_start(stack, True, True, 0)
        self.add(root)
        self.show_all()
        self.infobar.set_revealed(False)
        if self.app.snapshot:
            self.apply_snapshot(self.app.snapshot)

    @staticmethod
    def _page() -> Gtk.Box:
        return Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10, margin=18)

    def _overview(self) -> Gtk.Widget:
        t = self.t
        page = self._page()
        self.shield_img = Gtk.Image()
        shield = Gtk.Button(relief=Gtk.ReliefStyle.NONE, halign=Gtk.Align.CENTER)
        shield.get_style_context().add_class("gw-shield")
        shield.add(self.shield_img)
        shield.connect("clicked", self._toggle_pause)
        page.pack_start(shield, False, False, 0)

        self.state_label = Gtk.Label(justify=Gtk.Justification.CENTER, wrap=True)
        self.state_label.get_style_context().add_class("gw-state")
        self.hint_label = Gtk.Label(justify=Gtk.Justification.CENTER, wrap=True)
        self.hint_label.get_style_context().add_class("gw-hint")
        page.pack_start(self.state_label, False, False, 0)
        page.pack_start(self.hint_label, False, False, 0)

        grid = Gtk.Grid(column_spacing=16, row_spacing=6, margin_top=8, halign=Gtk.Align.CENTER)
        self.values = {}
        for row, key in enumerate(("public_ip", "ip_country", "timezone", "required", "last_check", "services")):
            k = Gtk.Label(label=t(f"overview.{key}"), xalign=1 if not t.rtl else 0)
            k.get_style_context().add_class("gw-key")
            v = Gtk.Label(xalign=0 if not t.rtl else 1, selectable=True)
            grid.attach(k, 0, row, 1, 1)
            grid.attach(v, 1, row, 1, 1)
            self.values[key] = v
        page.pack_start(grid, False, False, 0)

        self.reasons_label = Gtk.Label(wrap=True, justify=Gtk.Justification.CENTER)
        self.reasons_label.get_style_context().add_class("gw-reason")
        page.pack_start(self.reasons_label, False, False, 0)

        check = Gtk.Button(label=t("action.check_now"), halign=Gtk.Align.CENTER)
        check.get_style_context().add_class("suggested-action")
        check.connect("clicked", lambda _b: self.app.check_now())
        page.pack_end(check, False, False, 0)
        return page

    def _location(self) -> Gtk.Widget:
        t = self.t
        page = self._page()
        page.pack_start(Gtk.Label(label=t("location.country"), xalign=0), False, False, 0)
        page.pack_start(self._country_picker(), False, False, 0)

        page.pack_start(Gtk.Label(label=t("location.zones"), xalign=0, margin_top=8), False, False, 0)
        row = Gtk.Box(spacing=8)
        self.zone_combo = Gtk.ComboBoxText(hexpand=True)
        row.pack_start(self.zone_combo, True, True, 0)
        set_btn = Gtk.Button(label=t("location.set_zone"))
        set_btn.connect("clicked", self._set_zone)
        row.pack_start(set_btn, False, False, 0)
        page.pack_start(row, False, False, 0)

        page.pack_start(Gtk.Label(label=t("location.custom_list"), xalign=0, margin_top=8), False, False, 0)
        scroller = Gtk.ScrolledWindow(min_content_height=140, shadow_type=Gtk.ShadowType.IN)
        self.zone_text = Gtk.TextView(monospace=True, left_margin=6, top_margin=4)
        scroller.add(self.zone_text)
        page.pack_start(scroller, True, True, 0)
        buttons = Gtk.Box(spacing=8)
        save = Gtk.Button(label=t("location.save_list"))
        save.connect("clicked", self._save_zone_list)
        reset = Gtk.Button(label=t("location.reset_list"))
        reset.connect("clicked", self._reset_zone_list)
        buttons.pack_start(save, False, False, 0)
        buttons.pack_start(reset, False, False, 0)
        page.pack_start(buttons, False, False, 0)
        help_label = Gtk.Label(label=t("location.zone_help"), wrap=True, xalign=0)
        help_label.get_style_context().add_class("gw-hint")
        page.pack_start(help_label, False, False, 0)
        return page

    def _country_picker(self) -> Gtk.Widget:
        """A button showing the chosen country; it opens a popover with search + list."""
        t = self.t
        self.country_label = Gtk.Label(xalign=0, hexpand=True, ellipsize=3)
        inner = Gtk.Box(spacing=6)
        inner.pack_start(self.country_label, True, True, 0)
        inner.pack_end(Gtk.Image.new_from_icon_name("pan-down-symbolic", Gtk.IconSize.BUTTON), False, False, 0)
        button = Gtk.MenuButton()
        button.add(inner)

        popover = Gtk.Popover(relative_to=button)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, margin=8)
        self.country_search = Gtk.SearchEntry(placeholder_text=t("location.search"))
        box.pack_start(self.country_search, False, False, 0)
        self.country_list = Gtk.ListBox(activate_on_single_click=True)
        self.country_list.set_selection_mode(Gtk.SelectionMode.BROWSE)
        for code, name in sorted(timezones.countries().items(), key=lambda kv: kv[1]):
            row = Gtk.ListBoxRow()
            row.code = code
            row.haystack = f"{name} {code}".lower()
            row.add(Gtk.Label(label=f"{name} ({code})", xalign=0, margin=6))
            self.country_list.add(row)
        self.country_list.set_filter_func(self._country_filter)
        self.country_list.connect("row-activated", self._country_picked, popover)
        scroller = Gtk.ScrolledWindow(min_content_height=300, min_content_width=340,
                                      hscrollbar_policy=Gtk.PolicyType.NEVER)
        scroller.add(self.country_list)
        box.pack_start(scroller, True, True, 0)
        box.show_all()
        popover.add(box)
        button.set_popover(popover)

        self.country_search.connect("search-changed", lambda _e: self.country_list.invalidate_filter())
        self.country_search.connect("activate", self._country_enter, popover)
        self.country_search.connect("stop-search", lambda _e: popover.popdown())
        popover.connect("show", self._country_popover_shown)
        return button

    def _country_filter(self, row) -> bool:
        query = self.country_search.get_text().strip().lower()
        return not query or query in row.haystack

    def _country_popover_shown(self, _popover):
        self.country_search.set_text("")
        self.country_list.invalidate_filter()
        snap = self.app.snapshot
        current = snap["config"]["country"] if snap else None
        for row in self.country_list.get_children():
            if row.code == current:
                self.country_list.select_row(row)
                break
        GLib.idle_add(lambda: self.country_search.grab_focus() and False)

    def _country_enter(self, _entry, popover):
        visible = [r for r in self.country_list.get_children() if self._country_filter(r)]
        if visible:
            self._country_picked(self.country_list, visible[0], popover)

    def _country_picked(self, _listbox, row, popover):
        popover.popdown()
        snap = self.app.snapshot
        if snap and row.code != snap["config"]["country"]:
            names = timezones.countries()
            self.country_label.set_text(f"{names.get(row.code, row.code)} ({row.code})")
            self.app.update_config({"country": row.code})

    def _settings(self) -> Gtk.Widget:
        t = self.t
        page = self._page()
        grid = Gtk.Grid(column_spacing=12, row_spacing=8)
        grid.attach(Gtk.Label(label=t("settings.language"), xalign=0), 0, 0, 1, 1)
        self.lang_combo = Gtk.ComboBoxText()
        for code, name in languages().items():
            self.lang_combo.append(code, name)
        self.lang_combo.set_active_id(self.t.code)
        self.lang_combo.connect("changed", self._language_changed)
        grid.attach(self.lang_combo, 1, 0, 1, 1)
        grid.attach(Gtk.Label(label=t("settings.interval"), xalign=0), 0, 1, 1, 1)
        self.interval = Gtk.SpinButton.new_with_range(10, 3600, 5)
        self._interval_timer = None
        self.interval.connect("value-changed", self._interval_changed)
        grid.attach(self.interval, 1, 1, 1, 1)
        page.pack_start(grid, False, False, 0)

        page.pack_start(Gtk.Label(label=t("settings.layers"), xalign=0, margin_top=8), False, False, 0)
        self.layer_checks = {}
        for layer in ("processes", "internet", "firewall", "hosts", "browsers"):
            check = Gtk.CheckButton(label=t(f"layer.{layer}"))
            check.connect("toggled", self._layer_toggled, layer)
            self.layer_checks[layer] = check
            page.pack_start(check, False, False, 0)
            if layer == "internet":
                warn = Gtk.Label(label=t("settings.internet_warning"), wrap=True, xalign=0, margin_start=26)
                warn.get_style_context().add_class("gw-hint")
                page.pack_start(warn, False, False, 0)
        self.block_unknown = Gtk.CheckButton(label=t("settings.block_unknown"), margin_top=6)
        self.block_unknown.connect("toggled", self._block_unknown_toggled)
        page.pack_start(self.block_unknown, False, False, 0)
        self.reopen_check = Gtk.CheckButton(label=t("settings.reopen"))
        self.reopen_check.connect("toggled", self._reopen_toggled)
        page.pack_start(self.reopen_check, False, False, 0)

        page.pack_start(Gtk.Label(label=t("settings.activity"), xalign=0, margin_top=8), False, False, 0)
        self.activity_store = Gtk.ListStore(str, str)
        view = Gtk.TreeView(model=self.activity_store, headers_visible=False)
        view.append_column(Gtk.TreeViewColumn("", Gtk.CellRendererText(), text=0))
        msg = Gtk.CellRendererText(wrap_width=320)
        view.append_column(Gtk.TreeViewColumn("", msg, text=1))
        scroller = Gtk.ScrolledWindow(shadow_type=Gtk.ShadowType.IN)
        scroller.add(view)
        page.pack_start(scroller, True, True, 0)
        return page

    # ----- snapshot → widgets -------------------------------------------
    def _changed(self, key, value) -> bool:
        if self._seen.get(key, object()) == value:
            return False
        self._seen[key] = value
        return True

    def apply_snapshot(self, snap: dict | None) -> None:
        t = self.t
        self._updating = True
        try:
            state = snap["status"]["state"] if snap else "offline"
            self._render_state(state)
            if not snap:
                for v in self.values.values():
                    v.set_text("-")
                self.reasons_label.set_text(t("error.offline"))
                return
            st, cfg = snap["status"], snap["config"]
            names = timezones.countries()
            country = st.get("country")
            self.values["public_ip"].set_text(st.get("ip") or t("overview.unavailable"))
            self.values["ip_country"].set_text(
                f"{names.get(country, country)} ({country})" if country else t("overview.unavailable"))
            self.values["timezone"].set_text(st.get("zone") or "-")
            self.values["required"].set_text(f"{names.get(cfg['country'], cfg['country'])} ({cfg['country']})")
            last = st.get("last_check")
            self.values["last_check"].set_text(
                datetime.datetime.fromtimestamp(last).strftime("%H:%M:%S") if last else t("overview.never"))
            self.values["services"].set_text(", ".join(snap.get("services", [])))
            lines = [t(r["key"], **r["args"]) for r in st.get("reasons", [])]
            if lines and state == "paused":
                lines.insert(0, t("overview.would_block"))
            lines += list(st.get("errors", []))
            if "internet" in snap.get("applied", []):
                lines.append(t("overview.internet_cut"))
            closed = snap.get("closed", [])
            if closed and cfg.get("reopen_closed_sessions", True) and state != "protected":
                lines.append(t("overview.closed_pending", count=len(closed)))
            self.reasons_label.set_text("\n".join(lines))

            if self._changed("country", cfg["country"]):
                self.country_label.set_text(f"{names.get(cfg['country'], cfg['country'])} ({cfg['country']})")
            zones = snap.get("allowed_zones", [])
            if self._changed("zones", (tuple(zones), st.get("zone"))):
                self.zone_combo.remove_all()
                for z in zones:
                    self.zone_combo.append(z, z)
                if st.get("zone") in zones:
                    self.zone_combo.set_active_id(st["zone"])
                elif zones:
                    self.zone_combo.set_active(0)
            if self._changed("zone_text", tuple(zones)):
                self.zone_text.get_buffer().set_text("\n".join(zones))
            if self._changed("interval", cfg["interval_seconds"]):
                self.interval.set_value(cfg["interval_seconds"])
            for layer, check in self.layer_checks.items():
                check.set_active(cfg["layers"].get(layer, layer != "internet"))
            self.block_unknown.set_active(cfg["block_when_country_unknown"])
            self.reopen_check.set_active(cfg.get("reopen_closed_sessions", True))
            activity = snap.get("activity", [])
            if self._changed("activity", tuple(e["ts"] for e in activity)):
                self.activity_store.clear()
                for e in activity:
                    when = datetime.datetime.fromtimestamp(e["ts"]).strftime("%H:%M:%S")
                    self.activity_store.append([when, t(e["key"], **e.get("args", {}))])
        finally:
            self._updating = False

    def _render_state(self, state: str) -> None:
        t = self.t
        path = icon_path(state)
        if os.path.exists(path):
            self.shield_img.set_from_pixbuf(GdkPixbuf.Pixbuf.new_from_file_at_size(path, 132, 132))
        ctx = self.state_label.get_style_context()
        for cls in list(ctx.list_classes()):
            if cls.startswith("gw-") and cls != "gw-state":
                ctx.remove_class(cls)
        ctx.add_class(f"gw-{state}")
        self.state_label.set_text(t(f"state.{state}"))
        self.hint_label.set_text(t("shield.hint.paused" if state == "paused" else "shield.hint.active"))

    def show_error(self, message: str) -> None:
        self.info_label.set_text(message)
        self.infobar.set_message_type(Gtk.MessageType.ERROR)
        self.infobar.set_revealed(True)

    def show_info(self, message: str) -> None:
        self.info_label.set_text(message)
        self.infobar.set_message_type(Gtk.MessageType.INFO)
        self.infobar.set_revealed(True)

    # ----- widget handlers ----------------------------------------------
    def _on_delete(self, *_):
        if self.app.indicator is not None:
            self.hide()
            return True
        return False

    def _toggle_pause(self, _btn):
        snap = self.app.snapshot
        if snap:
            self.app.set_paused(not snap["config"]["paused"])

    def _set_zone(self, _btn):
        zone = self.zone_combo.get_active_id()
        if zone:
            self.app.request("set_timezone", timeout=20, zone=zone)

    def _zone_lines(self) -> list[str]:
        buf = self.zone_text.get_buffer()
        text = buf.get_text(buf.get_start_iter(), buf.get_end_iter(), False)
        return [line.strip() for line in text.splitlines() if line.strip()]

    def _save_zone_list(self, _btn):
        snap = self.app.snapshot
        if not snap:
            return
        zones = self._zone_lines()
        bad = [z for z in zones if not timezones.is_valid_zone(z)]
        if bad:
            self.show_error(self.t("location.invalid_zones", zones=", ".join(bad)))
            return
        self.app.update_config({"custom_timezones": {snap["config"]["country"]: zones}},
                               done_message=self.t("location.saved"))

    def _reset_zone_list(self, _btn):
        snap = self.app.snapshot
        if snap:
            self.app.update_config({"custom_timezones": {snap["config"]["country"]: []}})

    def _language_changed(self, combo):
        code = combo.get_active_id()
        if code and code != self.t.code:
            self.t.set_language(code)
            GLib.idle_add(self.app.relabel)

    def _interval_changed(self, spin):
        if self._updating:
            return
        if self._interval_timer:
            GLib.source_remove(self._interval_timer)

        def commit():
            self._interval_timer = None
            self.app.update_config({"interval_seconds": int(spin.get_value())})
            return False

        self._interval_timer = GLib.timeout_add(900, commit)

    def _layer_toggled(self, check, layer):
        if not self._updating:
            self.app.update_config({"layers": {layer: check.get_active()}})

    def _reopen_toggled(self, check):
        if not self._updating:
            self.app.update_config({"reopen_closed_sessions": check.get_active()})

    def _block_unknown_toggled(self, check):
        if not self._updating:
            self.app.update_config({"block_when_country_unknown": check.get_active()})


class WardenApp(Gtk.Application):
    def __init__(self, start_hidden: bool = False):
        super().__init__(application_id=APP_ID, flags=Gio.ApplicationFlags.FLAGS_NONE)
        self.start_hidden = start_hidden
        self.t = Translator(self._saved_language())
        self.snapshot: dict | None = None
        self.window: Panel | None = None
        self.indicator = None
        self._polling = False
        self._reopening = False

    @staticmethod
    def _saved_language() -> str:
        from .. import config
        return config.load().get("language", "en")

    # ----- lifecycle ------------------------------------------------------
    def do_startup(self):
        Gtk.Application.do_startup(self)
        provider = Gtk.CssProvider()
        provider.load_from_data(CSS)
        from gi.repository import Gdk
        Gtk.StyleContext.add_provider_for_screen(Gdk.Screen.get_default(), provider,
                                                 Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        self._build_indicator()
        self.hold()  # keep running while only the tray icon is visible
        self.poll()
        GLib.timeout_add(POLL_MS, self.poll)

    def do_activate(self):
        if self.window is None:
            self.window = Panel(self)
            if self.start_hidden and self.indicator is not None:
                self.window.hide()
                self.start_hidden = False
                return
        self.window.show()
        self.window.present()

    # ----- tray ---------------------------------------------------------
    def _build_indicator(self):
        if Indicator is None:
            return
        self.indicator = Indicator.Indicator.new(
            "geowarden", icon_path("starting"), Indicator.IndicatorCategory.SYSTEM_SERVICES)
        self.indicator.set_status(Indicator.IndicatorStatus.ACTIVE)
        self.indicator.set_title("GeoWarden")
        self._build_menu()

    def _build_menu(self):
        if self.indicator is None:
            return
        t = self.t
        menu = Gtk.Menu()
        self.menu_state = Gtk.MenuItem(label=t("state.starting"), sensitive=False)
        menu.append(self.menu_state)
        menu.append(Gtk.SeparatorMenuItem())
        open_item = Gtk.MenuItem(label=t("action.open"))
        open_item.connect("activate", lambda _i: self.activate())
        menu.append(open_item)
        check_item = Gtk.MenuItem(label=t("action.check_now"))
        check_item.connect("activate", lambda _i: self.check_now())
        menu.append(check_item)
        self.menu_pause = Gtk.MenuItem(label=t("action.pause"))
        self.menu_pause.connect("activate", lambda _i: self.snapshot and self.set_paused(
            not self.snapshot["config"]["paused"]))
        menu.append(self.menu_pause)
        menu.append(Gtk.SeparatorMenuItem())
        quit_item = Gtk.MenuItem(label=t("action.quit_tray"))
        quit_item.connect("activate", lambda _i: self.quit())
        menu.append(quit_item)
        menu.show_all()
        self.indicator.set_menu(menu)
        self.indicator.set_secondary_activate_target(open_item)
        self._render_tray()

    def _render_tray(self):
        if self.indicator is None:
            return
        state = self.snapshot["status"]["state"] if self.snapshot else "offline"
        self.indicator.set_icon_full(icon_path(state), self.t(f"state.{state}"))
        self.menu_state.set_label(self.t(f"state.{state}"))
        paused = bool(self.snapshot and self.snapshot["config"]["paused"])
        self.menu_pause.set_label(self.t("action.resume" if paused else "action.pause"))
        self.menu_pause.set_sensitive(self.snapshot is not None)

    def relabel(self):
        # Language is a per-machine preference stored by the service; failure here is cosmetic.
        self.update_config({"language": self.t.code}, quiet=True)
        self._build_menu()
        if self.window:
            self.window.build()
        return False

    # ----- service calls -------------------------------------------------
    def poll(self):
        if self._polling:
            return True
        self._polling = True

        def done(snap):
            self._polling = False
            self._apply(snap)

        def failed(_exc):
            self._polling = False
            self._apply(None)

        run_async(lambda: protocol.call("status", timeout=3), done, failed)
        return True

    def _apply(self, snap):
        self.snapshot = snap
        if snap and snap["config"].get("language") and snap["config"]["language"] != self.t.code \
                and not getattr(self, "_lang_synced", False):
            self._lang_synced = True
            self.t.set_language(snap["config"]["language"])
            self._build_menu()
            if self.window:
                self.window.build()
        self._lang_synced = True
        self._maybe_reopen(snap)
        self._render_tray()
        if self.window:
            self.window.apply_snapshot(snap)

    def _maybe_reopen(self, snap):
        if not snap or snap["status"]["state"] != "protected":
            return
        if not snap["config"].get("reopen_closed_sessions", True):
            return
        records = snap.get("closed") or []
        if not records or self._reopening:
            return
        self._reopening = True
        ids = [r["id"] for r in records]

        def forget_then_open():
            # Acknowledge first so a slow poll can never open the same session twice.
            protocol.call("forget_closed", ids=ids)
            return reopen.reopen_all(records)    # one window, a tab per session

        def done(_opened):
            self._reopening = False
            self.poll()

        def failed(_exc):
            self._reopening = False

        run_async(forget_then_open, done, failed)

    def _report(self, exc, quiet=False):
        if quiet or self.window is None:
            return
        if isinstance(exc, protocol.RequestFailed) and exc.code == "permission":
            self.window.show_error(self.t("error.permission"))
        elif isinstance(exc, protocol.ServiceUnavailable):
            self.window.show_error(self.t("error.offline"))
        else:
            self.window.show_error(self.t("error.generic", message=str(exc)))
        if not self.window.get_visible():
            self.activate()

    def request(self, command, timeout=8, done_message=None, quiet=False, **params):
        def done(_result):
            if done_message and self.window:
                self.window.show_info(done_message)
            self.poll()
            GLib.timeout_add(1500, lambda: self.poll() and False)

        run_async(lambda: protocol.call(command, timeout=timeout, **params), done,
                  lambda exc: self._report(exc, quiet))

    def check_now(self):
        self.request("check")

    def set_paused(self, paused: bool):
        self.request("set_paused", paused=paused)

    def update_config(self, patch: dict, done_message=None, quiet=False):
        self.request("update_config", patch=patch, done_message=done_message, quiet=quiet)


def run(start_hidden: bool = False) -> int:
    app = WardenApp(start_hidden=start_hidden)
    return app.run([])
