"""The central GlassToys settings window."""

import datetime
import json
import os
import shutil

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, GLib, Gtk, Pango

from . import APP_NAME, __version__, glass
from .config import CONFIG_FILE
from .glass import AppIcon, Segmented, button, card, label, scrolled
from .modules import base as B
from .shortcuts import from_event, ibus_keys_holding, normalize

ACCENTS = [("#0A84FF", "Blue"), ("#5E5CE6", "Indigo"), ("#BF5AF2", "Purple"), ("#FF375F", "Pink"),
           ("#FF453A", "Red"), ("#FF9F0A", "Orange"), ("#FFD60A", "Yellow"), ("#30D158", "Green"),
           ("#64D2FF", "Cyan"), ("#8E8E93", "Graphite")]


def row(title, desc=None, control=None, icon=None):
    """A settings row: title and description on the left, a control on the right."""
    box = Gtk.Box(spacing=14)
    box.get_style_context().add_class("card-row")
    if icon is not None:
        box.pack_start(icon, False, False, 0)
    texts = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
    texts.set_valign(Gtk.Align.CENTER)
    texts.pack_start(label(title, wrap=True), False, False, 0)
    if desc:
        d = label(desc, "dim", "caption", wrap=True)
        d.set_max_width_chars(70)
        texts.pack_start(d, False, False, 0)
    box.pack_start(texts, True, True, 0)
    if control is not None:
        control.set_valign(Gtk.Align.CENTER)
        box.pack_end(control, False, False, 0)
    return box


def section_title(text):
    lb = label(text.upper(), "section")
    lb.set_margin_start(6)
    lb.set_margin_top(18)
    lb.set_margin_bottom(8)
    return lb


class ColorButton(Gtk.Button):
    def __init__(self, value, on_change, alpha=False, title="Choose a colour"):
        super().__init__()
        self.value, self.on_change, self.alpha, self.title = value, on_change, alpha, title
        self.get_style_context().add_class("small")
        box = Gtk.Box(spacing=8)
        self.swatch = Gtk.DrawingArea()
        self.swatch.set_size_request(22, 16)
        self.swatch.connect("draw", self._draw)
        self.text = label(value.upper(), "mono", "caption")
        box.pack_start(self.swatch, False, False, 0)
        box.pack_start(self.text, False, False, 0)
        self.add(box)
        self.connect("clicked", self._pick)

    def _draw(self, _w, cr):
        h = self.value.lstrip("#")
        r, g, b = (int(h[i:i + 2], 16) / 255 for i in (0, 2, 4))
        a = int(h[6:8], 16) / 255 if len(h) == 8 else 1
        for i in range(0, 22, 5):             # checkerboard shows transparency
            for j in range(0, 16, 5):
                cr.rectangle(i, j, 5, 5)
                cr.set_source_rgb(*((0.8,) * 3 if (i + j) // 5 % 2 else (1,) * 3))
                cr.fill()
        glass.rounded_rect(cr, 0, 0, 22, 16, 5)
        cr.set_source_rgba(r, g, b, a)
        cr.fill_preserve()
        cr.set_source_rgba(1, 1, 1, 0.3)
        cr.set_line_width(1)
        cr.stroke()

    def _pick(self, *_):
        dlg = Gtk.ColorChooserDialog(title=self.title, transient_for=self.get_toplevel())
        dlg.set_use_alpha(self.alpha)
        rgba = Gdk.RGBA()
        h = self.value.lstrip("#")
        rgba.parse("#" + h[:6])
        if len(h) == 8:
            rgba.alpha = int(h[6:8], 16) / 255
        dlg.set_rgba(rgba)
        if dlg.run() == Gtk.ResponseType.OK:
            c = dlg.get_rgba()
            v = "#{:02X}{:02X}{:02X}".format(round(c.red * 255), round(c.green * 255), round(c.blue * 255))
            if self.alpha:
                v += "{:02X}".format(round(c.alpha * 255))
            self.set_value(v)
            self.on_change(v)
        dlg.destroy()

    def set_value(self, v):
        self.value = v
        self.text.set_text(v.upper())
        self.swatch.queue_draw()


class ShortcutButton(Gtk.Button):
    """Shows a shortcut as keycaps; click to record a new one. Esc cancels, Backspace clears."""

    def __init__(self, app, module, action, on_change=None):
        super().__init__()
        self.app, self.module, self.action, self.on_change = app, module, action, on_change
        self.get_style_context().add_class("small")
        self.recording = False
        self._handler = 0
        self._grab_seat = None
        self.connect("clicked", self._start)
        self.refresh()

    def refresh(self):
        child = self.get_child()
        if child:
            self.remove(child)
        accel = self.app.shortcut_for(self.module, self.action)
        if self.recording:
            w = label("Press keys…  Esc cancels · ⌫ clears", "accent-text", "caption")
        elif accel:
            w = glass.accel_chips(accel)
        else:
            w = label("Not set", "faint", "caption")
        self.add(w)
        self.show_all()

    def _start(self, *_):
        if self.recording:
            return
        self.recording = True
        self.refresh()
        top = self.get_toplevel()
        self._handler = top.connect("key-press-event", self._key)
        seat = Gdk.Display.get_default().get_default_seat()
        if top.get_window() is not None:
            st = seat.grab(top.get_window(), Gdk.SeatCapabilities.KEYBOARD, False, None, None, None)
            if st == Gdk.GrabStatus.SUCCESS:
                self._grab_seat = seat
        self.app.shortcuts.sync({})      # so our own shortcuts don't fire while recording

    def _stop(self):
        top = self.get_toplevel()
        if self._handler:
            top.disconnect(self._handler)
            self._handler = 0
        if self._grab_seat is not None:
            self._grab_seat.ungrab()
            self._grab_seat = None
        self.recording = False
        self.app.sync_shortcuts()
        self.refresh()

    def _key(self, _w, ev):
        if ev.keyval == Gdk.KEY_Escape and not ev.state & Gtk.accelerator_get_default_mod_mask():
            self._stop()
            return True
        if ev.keyval in (Gdk.KEY_BackSpace, Gdk.KEY_Delete) and not ev.state & Gtk.accelerator_get_default_mod_mask():
            self.app.set_shortcut(self.module, self.action, "")
            self._stop()
            if self.on_change:
                self.on_change()
            return True
        accel = from_event(ev)
        if accel is None:
            return True
        self.app.set_shortcut(self.module, self.action, accel)
        self._stop()
        if self.on_change:
            self.on_change()
        return True


class SettingsWindow(glass.GlassWindow):
    def __init__(self, app):
        super().__init__(kind="app", radius=26, shadow=34, title=APP_NAME)
        self.app = app
        self.set_wmclass("glasstoys", "GlassToys")
        self.set_icon_name("glasstoys")
        self.set_glass_size(1120, 760)
        self.set_position(Gtk.WindowPosition.CENTER)
        self.pages = {}
        self.visibility = []      # (widget, section, when)
        self.app.config.listen("*", self._config_changed)
        self.header.title.set_text("")

        root = Gtk.Box()
        self.add(root)
        # sidebar
        side = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        side.set_size_request(258, -1)
        brand = Gtk.Box(spacing=10)
        brand.set_margin_start(20)
        brand.set_margin_top(2)
        brand.set_margin_bottom(12)
        brand.pack_start(AppIcon("view-app-grid-symbolic", "indigo", 30), False, False, 0)
        bt = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        bt.pack_start(label(APP_NAME, "title-3"), False, False, 0)
        bt.pack_start(label(f"Version {__version__}", "faint", "small"), False, False, 0)
        brand.pack_start(bt, False, False, 0)
        side.pack_start(brand, False, False, 0)
        self.search = Gtk.SearchEntry(placeholder_text="Search settings")
        self.search.get_style_context().add_class("search")
        self.search.set_margin_start(14)
        self.search.set_margin_end(14)
        self.search.set_margin_bottom(10)
        self.search.connect("search-changed", self._filter_nav)
        side.pack_start(self.search, False, False, 0)
        self.nav = Gtk.ListBox()
        self.nav.set_selection_mode(Gtk.SelectionMode.SINGLE)
        self.nav.connect("row-selected", self._nav_selected)
        self.nav.set_header_func(self._nav_header)
        self.nav_rows = {}
        self._add_nav("dashboard", "Dashboard", "view-grid-symbolic", "graphite")
        self._add_nav("general", "General", "emblem-system-symbolic", "graphite")
        self._add_nav("shortcuts", "Shortcuts", "input-keyboard-symbolic", "graphite")
        for m in app.modules:
            self._add_nav(m.id, m.name, m.icon, m.gradient, module=m)
        self._add_nav("about", "About", "help-about-symbolic", "graphite")
        side.pack_start(scrolled(self.nav), True, True, 0)
        root.pack_start(side, False, False, 0)
        # content
        self.stack = Gtk.Stack()
        self.stack.set_transition_type(Gtk.StackTransitionType.CROSSFADE)
        self.stack.set_transition_duration(180)
        root.pack_start(self.stack, True, True, 0)
        self.connect("key-press-event", self._on_key)
        self.connect("delete-event", self._on_delete)

    # ── navigation ────────────────────────────────────────────────────
    def _add_nav(self, key, title, icon, gradient, module=None):
        r = Gtk.ListBoxRow()
        r.get_style_context().add_class("nav")
        r.key, r.module = key, module
        b = Gtk.Box(spacing=11)
        b.pack_start(AppIcon(icon, gradient, 26), False, False, 0)
        b.pack_start(label(title), True, True, 0)
        if module is not None:
            dot = Gtk.Box()
            dot.set_valign(Gtk.Align.CENTER)
            dot.get_style_context().add_class("status-dot")
            r.dot = dot
            b.pack_end(dot, False, False, 4)
            self._update_dot(r)
        r.add(b)
        r.search_text = (title + " " + (module.summary + " " + module.description if module else "")).lower()
        if module is not None:
            for g in module.schema():
                r.search_text += " " + g.title.lower() + " " + " ".join(
                    getattr(f, "label", "").lower() for f in g.fields)
        self.nav.add(r)
        self.nav_rows[key] = r

    def _update_dot(self, r):
        ctx = r.dot.get_style_context()
        if r.module.enabled and self.app.module_available(r.module):
            ctx.remove_class("off")
            r.dot.set_tooltip_text("On")
        else:
            ctx.add_class("off")
            r.dot.set_tooltip_text("Off")

    def _nav_header(self, row_, before):
        if row_.module is not None and (before is None or before.module is None):
            h = label("UTILITIES", "section")
            h.set_margin_start(22)
            h.set_margin_top(14)
            h.set_margin_bottom(4)
            row_.set_header(h)
        elif row_.key == "about":
            sep = Gtk.Box()
            sep.set_size_request(-1, 14)
            row_.set_header(sep)
        else:
            row_.set_header(None)

    def _filter_nav(self, entry):
        q = entry.get_text().strip().lower()
        first = None
        for r in self.nav_rows.values():
            vis = not q or all(w in r.search_text for w in q.split())
            r.set_visible(vis)
            if vis and first is None and r.module is not None:
                first = r
        if q and first is not None:
            self.nav.select_row(first)

    def _nav_selected(self, _lb, r):
        if r is None:
            return
        self.show_page(r.key)

    def show_page(self, key):
        if key not in self.pages:
            builder = {"dashboard": self._build_dashboard, "general": self._build_general,
                       "shortcuts": self._build_shortcuts, "about": self._build_about}.get(key)
            if builder is None:
                m = self.app.by_id.get(key)
                if m is None:
                    return
                page = self._build_module(m)
            else:
                page = builder()
            self.pages[key] = page
            self.stack.add_named(page, key)
            page.show_all()
            self._apply_visibility()
        self.stack.set_visible_child_name(key)
        r = self.nav_rows.get(key)
        if r is not None and self.nav.get_selected_row() is not r:
            self.nav.select_row(r)

    def open(self, page=None):
        if page:
            m = self.app.find_module(page)
            page = m.id if m else page
        if not self.get_visible():
            self.show_page(page or "dashboard")
            self.fade_in()
            self._apply_visibility()       # show_all() in fade_in re-shows conditional rows
        elif page:
            self.show_page(page)
        self.present_with_time(Gtk.get_current_event_time() or 0)
        GLib.timeout_add(80, lambda: (self.get_window() and self.get_window().focus(0), False)[1])
        row = self.nav.get_selected_row()
        if row is not None:
            GLib.idle_add(lambda: (row.grab_focus(), False)[1])

    def _on_delete(self, *_):
        self.fade_out(self.destroy)
        return True

    def _on_key(self, _w, ev):
        ctrl = ev.state & Gdk.ModifierType.CONTROL_MASK
        if ev.keyval == Gdk.KEY_Escape and self.search.get_text():
            self.search.set_text("")
            return True
        if ctrl and ev.keyval in (Gdk.KEY_f, Gdk.KEY_e):
            self.search.grab_focus()
            return True
        if ctrl and ev.keyval in (Gdk.KEY_w, Gdk.KEY_q):
            self.close()
            return True
        return False

    def _page(self):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        box.set_margin_start(34)
        box.set_margin_end(34)
        box.set_margin_bottom(30)
        box.set_margin_top(6)
        clamp = Gtk.Box()
        box.set_size_request(640, -1)
        clamp.set_center_widget(box)
        sw = scrolled(clamp)
        sw.content = box
        return sw

    # ── dashboard ─────────────────────────────────────────────────────
    def _build_dashboard(self):
        page = self._page()
        c = page.content
        hero = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        hero.pack_start(label("Welcome to GlassToys", "title-0"), False, False, 0)
        hero.pack_start(label("Twelve utilities for a faster Linux desktop. Turn on what you need, "
                              "set a shortcut, and they're a key press away.", "dim", wrap=True), False, False, 0)
        c.pack_start(hero, False, False, 4)
        if not self.app.x11_session:
            c.pack_start(self._wayland_box(), False, False, 12)
        flow = Gtk.FlowBox()
        flow.set_selection_mode(Gtk.SelectionMode.NONE)
        flow.set_min_children_per_line(2)
        flow.set_max_children_per_line(3)
        flow.set_column_spacing(12)
        flow.set_row_spacing(12)
        flow.set_homogeneous(True)
        flow.set_margin_top(18)
        self.tiles = {}
        for m in self.app.modules:
            flow.add(self._tile(m))
        c.pack_start(flow, False, False, 0)
        GLib.timeout_add_seconds(2, self._refresh_tiles)
        return page

    def _tile(self, m):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        box.get_style_context().add_class("card")
        inner = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        inner.set_margin_start(16)
        inner.set_margin_end(14)
        inner.set_margin_top(14)
        inner.set_margin_bottom(12)
        top = Gtk.Box(spacing=10)
        top.pack_start(AppIcon(m.icon, m.gradient, 40), False, False, 0)
        sw = Gtk.Switch(active=m.enabled)
        sw.set_valign(Gtk.Align.START)
        sw.set_sensitive(self.app.module_available(m))
        sw.connect("notify::active", lambda s, _p, m=m: m.set("enabled", s.get_active()))
        top.pack_end(sw, False, False, 0)
        inner.pack_start(top, False, False, 0)
        inner.pack_start(label(m.name, "title-3"), False, False, 2)
        summ = label(m.summary, "dim", "caption", wrap=True)
        summ.set_lines(2)
        summ.set_ellipsize(Pango.EllipsizeMode.END)
        summ.set_size_request(-1, 34)
        summ.set_yalign(0)
        inner.pack_start(summ, False, False, 0)
        bottom = Gtk.Box(spacing=6)
        status = label("", "accent-text", "small", ellipsize=True)
        accel = self.app.shortcut_for(m, m.actions[0]) if m.actions else ""
        chips = glass.accel_chips(accel) if accel else label("", "faint", "small")
        bottom.pack_start(chips, False, False, 0)
        bottom.pack_start(status, True, True, 0)
        more = button(None, "go-next-symbolic", "flat", "circular", "dim", tooltip=f"{m.name} settings",
                      cb=lambda m=m: self.show_page(m.id))
        bottom.pack_end(more, False, False, 0)
        if m.actions and m.actions[0].launcher:
            launch = button("Open", None, "small", "pill", tooltip=m.actions[0].label,
                            cb=lambda m=m: self._try(m))
            bottom.pack_end(launch, False, False, 0)
        inner.pack_start(bottom, False, False, 0)
        box.pack_start(inner, True, True, 0)
        self.tiles[m.id] = (sw, status)
        self._set_tile_status(m)
        return box

    def _try(self, m):
        a = m.actions[0]
        self.app.handle({"cmd": "run", "module": m.id, "action": a.id})

    def _set_tile_status(self, m):
        sw, status = self.tiles[m.id]
        st = None
        try:
            st = m.status() if m.running else None
        except Exception:
            st = None
        status.set_text(st or "")

    def _refresh_tiles(self):
        if "dashboard" not in self.pages:
            return False
        for m in self.app.modules:
            if m.id in self.tiles:
                self._set_tile_status(m)
        return True

    def _wayland_box(self):
        from . import gshell
        b = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        b.get_style_context().add_class("warning-box")
        names = ", ".join(m.name for m in self.app.modules if m.needs_x11)
        state = gshell.extension_state()
        if state == "installed":
            title = "Log out and back in to finish setting up"
            text = ("GNOME on Wayland only lets its own shell capture the screen, place windows or watch the "
                    "mouse, so GlassToys comes with a small GNOME Shell extension that does it on its behalf. "
                    "It's installed, and GNOME loads new extensions when you log in. Until then these are "
                    f"unavailable: {names}.")
        else:
            title = "One more step for Wayland"
            text = ("GNOME on Wayland only lets its own shell capture the screen, place windows or watch the "
                    "mouse. Run ./install.sh from the GlassToys folder to add the small GlassToys Shell "
                    f"extension, then log out and back in. Until then these are unavailable: {names}.")
        b.pack_start(label(title, "heading", "warning-text"), False, False, 0)
        b.pack_start(label(text, "caption", wrap=True), False, False, 0)
        return b

    # ── general ───────────────────────────────────────────────────────
    def _build_general(self):
        page = self._page()
        c = page.content
        c.pack_start(self._hero(AppIcon("emblem-system-symbolic", "graphite", 64), "General",
                                "How GlassToys looks and behaves everywhere."), False, False, 0)
        cfg = self.app.config
        c.pack_start(section_title("Appearance"), False, False, 0)
        theme = Segmented([("system", "System"), ("light", "Light"), ("dark", "Dark")],
                          cfg.get("general", "theme"), lambda v: cfg.set("general", "theme", v))
        accents = Gtk.Box(spacing=6)
        for hexv, name in ACCENTS:
            accents.pack_start(self._accent_dot(hexv, name), False, False, 0)
        trans = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 0, 1, 0.05)
        trans.set_value(cfg.get("general", "transparency"))
        trans.set_draw_value(False)
        trans.set_size_request(200, -1)
        trans.connect("value-changed", lambda s: cfg.set("general", "transparency", round(s.get_value(), 2)))
        tbox = Gtk.Box(spacing=8)
        tbox.pack_start(label("Clear", "faint", "small"), False, False, 0)
        tbox.pack_start(trans, False, False, 0)
        tbox.pack_start(label("Frosted", "faint", "small"), False, False, 0)
        c.pack_start(card(
            row("Theme", "Follow GNOME's light or dark style, or pick one.", theme),
            row("Accent colour", "Used for highlights, selections and switches.", accents),
            row("Glass", "How much of the background shows through.", tbox),
            row("Reduce transparency", "Use nearly solid surfaces for the best legibility.",
                self._switch("general", "reduce_transparency")),
            row("Animations", "Fluid motion when windows and popups open and close.",
                self._switch("general", "animations"))), False, False, 0)
        c.pack_start(section_title("Behaviour"), False, False, 0)
        c.pack_start(card(
            row("Start at login", "Run GlassToys in the background when you sign in.",
                self._switch("general", "autostart")),
            row("Show in the top bar", "A menu with quick actions for every utility.",
                self._switch("general", "show_tray")),
            row("On-screen confirmations", "Small glass toasts such as “Copied #0A84FF”.",
                self._switch("general", "osd"))), False, False, 0)
        c.pack_start(section_title("System check"), False, False, 0)
        c.pack_start(card(*self._diagnostics()), False, False, 0)
        c.pack_start(section_title("Backup"), False, False, 0)
        bb = Gtk.Box(spacing=8)
        bb.pack_start(button("Export…", "document-save-symbolic", "small", cb=self._export), False, False, 0)
        bb.pack_start(button("Import…", "document-open-symbolic", "small", cb=self._import), False, False, 0)
        c.pack_start(card(row("Settings file", CONFIG_FILE.replace(os.path.expanduser("~"), "~"), bb)),
                     False, False, 0)
        return page

    def _accent_dot(self, hexv, name):
        b = Gtk.Button()
        b.set_relief(Gtk.ReliefStyle.NONE)
        b.get_style_context().add_class("flat")
        b.get_style_context().add_class("circular")
        b.set_tooltip_text(name)
        da = Gtk.DrawingArea()
        da.set_size_request(20, 20)

        def draw(_w, cr):
            r, g, bl = glass.hex_rgb(hexv)
            cr.arc(10, 10, 9, 0, 6.3)
            cr.set_source_rgb(r, g, bl)
            cr.fill()
            if (self.app.config.get("general", "accent") or "").upper() == hexv.upper():
                cr.arc(10, 10, 3.5, 0, 6.3)
                cr.set_source_rgb(1, 1, 1)
                cr.fill()
        da.connect("draw", draw)
        b.add(da)

        def pick(*_):
            self.app.config.set("general", "accent", hexv)
            self.queue_draw()
        b.connect("clicked", pick)
        return b

    def _diagnostics(self):
        from . import capture, ocr_engine
        rows = []

        def status(ok, good, bad):
            lb = label(good if ok else bad, "badge", "green" if ok else "orange")
            return lb
        if self.app.wayland:
            rows.append(row("Display server", "On Wayland, the GlassToys Shell extension does what GNOME "
                            "doesn't let apps do themselves (screen capture, typing, window placement).",
                            status(self.app.x11_session, "Wayland · Shell extension active",
                                   "Wayland · extension not running")))
        else:
            rows.append(row("Display server", "Every utility works in an X11 session.",
                            status(self.app.x11_session, "X11", "Unknown")))
        langs = ocr_engine.languages()
        rows.append(row("Tesseract OCR", "Powers OCR, Text Extractor and image-to-text paste. More languages: "
                        "sudo apt install tesseract-ocr-<lang>",
                        status(bool(langs), f"{len(langs)} language{'s' if len(langs) != 1 else ''}", "Not found")))
        rows.append(row("FFmpeg", "Used by Advanced Paste to transcode audio and video.",
                        status(bool(shutil.which("ffmpeg")), "Installed", "Not found")))
        rows.append(row("Pillow", "Makes the glass blur smoother.",
                        status(capture.Image is not None, "Installed", "Optional")))
        return rows

    def _export(self):
        dlg = Gtk.FileChooserNative.new("Export settings", self, Gtk.FileChooserAction.SAVE, "Export", None)
        dlg.set_current_name("glasstoys-settings.json")
        if dlg.run() == Gtk.ResponseType.ACCEPT:
            self.app.config.save()
            shutil.copyfile(CONFIG_FILE, dlg.get_filename())
            self.app.osd.show("Settings exported", os.path.basename(dlg.get_filename()), icon="document-save-symbolic")

    def _import(self):
        dlg = Gtk.FileChooserNative.new("Import settings", self, Gtk.FileChooserAction.OPEN, "Import", None)
        if dlg.run() == Gtk.ResponseType.ACCEPT:
            try:
                with open(dlg.get_filename()) as f:
                    data = json.load(f)
                for sect in ("general", "modules", "shortcuts"):
                    if isinstance(data.get(sect), dict):
                        self.app.config.data[sect] = data[sect]
                self.app.config.save()
                self.app.osd.show("Settings imported", "Restart GlassToys to apply everything",
                                  icon="document-open-symbolic")
            except (OSError, ValueError) as e:
                self.app.osd.show("Couldn't import", str(e), icon="dialog-warning-symbolic", gradient="orange")

    # ── shortcuts overview ────────────────────────────────────────────
    def _build_shortcuts(self):
        page = self._page()
        c = page.content
        c.pack_start(self._hero(AppIcon("input-keyboard-symbolic", "graphite", 64), "Shortcuts",
                                "Every global shortcut in one place. Click one to change it; press "
                                "Backspace while recording to remove it."), False, False, 0)
        self.shortcut_rows = []
        for m in self.app.modules:
            if not m.actions:
                continue
            c.pack_start(section_title(m.name), False, False, 0)
            rows = []
            for a in m.actions:
                rows.append(self._shortcut_row(m, a))
            c.pack_start(card(*rows), False, False, 0)
        return page

    def _shortcut_row(self, m, a):
        warn = label("", "warning-text", "small", wrap=True)
        sb = ShortcutButton(self.app, m, a)
        reset = button(None, "edit-undo-symbolic", "flat", "circular", "dim", tooltip="Reset to default")
        controls = Gtk.Box(spacing=4)
        controls.pack_start(sb, False, False, 0)
        controls.pack_start(reset, False, False, 0)
        r = row(a.label, a.desc, controls)
        texts = r.get_children()[0]
        texts.pack_start(warn, False, False, 0)
        # IBus grabs its emoji keys itself, so both would fire; freeing the key is opt-in.
        free = button("Free this shortcut from IBus", "edit-clear-symbolic", "small",
                      tooltip="Remove this key from IBus's emoji hotkeys; its other keys stay")
        free.set_halign(Gtk.Align.START)
        free.set_no_show_all(True)
        texts.pack_start(free, False, False, 4)

        def update(*_):
            accel = self.app.shortcut_for(m, a)
            clash = self.app.conflicts(accel, skip=f"{m.id}.{a.id}") if accel else None
            warn.set_text(f"Also used by {clash}" if clash else "")
            warn.set_visible(bool(clash))
            ibus = ibus_keys_holding(accel) if accel else []
            free.set_visible(bool(ibus))
            if ibus and clash and not clash.startswith("IBus"):
                warn.set_text(f"Also used by {clash} and IBus")
            reset.set_visible(normalize(a.default) != accel)
            if not m.enabled:
                sb.set_tooltip_text(f"{m.name} is off, so this shortcut is inactive")

        def do_free():
            self.app.free_from_ibus(self.app.shortcut_for(m, a))
            update()
        free.connect("clicked", lambda *_: do_free())

        def do_reset():
            self.app.set_shortcut(m, a, a.default)
            sb.refresh()
            update()
        reset.connect("clicked", lambda *_: do_reset())
        sb.on_change = update
        GLib.idle_add(lambda: (update(), False)[1])
        return r

    # ── about ─────────────────────────────────────────────────────────
    def _build_about(self):
        page = self._page()
        c = page.content
        c.pack_start(self._hero(AppIcon("view-app-grid-symbolic", "indigo", 64), APP_NAME,
                                f"Version {__version__}. Utilities in the spirit of Microsoft PowerToys, "
                                "rebuilt for GNOME in a Liquid Glass style."), False, False, 0)
        lines = [
            ("Source", "github.com/sudipnext/glasstoys"),
            ("Logs", "~/.local/state/glasstoys/glasstoys.log"),
            ("Command line", "glasstoys --help"),
            ("Licence", "MIT"),
        ]
        c.pack_start(section_title("Details"), False, False, 0)
        c.pack_start(card(*[row(k, None, label(v, "dim", selectable=True)) for k, v in lines]), False, False, 0)
        c.pack_start(section_title("Privacy"), False, False, 0)
        c.pack_start(card(row("Everything stays on this computer",
                              "No network access, no telemetry. Key events are only watched for the "
                              "double-Ctrl gesture and auto-hide cursor, and only while those are on; "
                              "no keystrokes are stored.")), False, False, 0)
        quit_b = button("Quit GlassToys", "application-exit-symbolic", "destructive", "small",
                        cb=self.app.quit)
        quit_b.set_halign(Gtk.Align.START)
        quit_b.set_margin_top(18)
        c.pack_start(quit_b, False, False, 0)
        return page

    # ── module pages ──────────────────────────────────────────────────
    def _hero(self, icon, title, desc, control=None, extra=None):
        box = Gtk.Box(spacing=18)
        box.get_style_context().add_class("hero")
        box.set_margin_bottom(6)
        box.pack_start(icon, False, False, 0)
        texts = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        texts.set_valign(Gtk.Align.CENTER)
        texts.pack_start(label(title, "title-1"), False, False, 0)
        d = label(desc, "dim", wrap=True)
        d.set_max_width_chars(72)
        texts.pack_start(d, False, False, 0)
        if extra is not None:
            texts.pack_start(extra, False, False, 4)
        box.pack_start(texts, True, True, 0)
        if control is not None:
            control.set_valign(Gtk.Align.CENTER)
            box.pack_end(control, False, False, 0)
        return box

    def _build_module(self, m):
        page = self._page()
        c = page.content
        en = Gtk.Switch(active=m.enabled)
        en.get_style_context().add_class("accent")
        en.set_sensitive(self.app.module_available(m))
        en.connect("notify::active", lambda s, _p: m.set("enabled", s.get_active()))
        actions = Gtk.Box(spacing=8)
        if m.actions and m.actions[0].launcher:
            actions.pack_start(button(m.actions[0].label, "media-playback-start-symbolic", "small", "pill",
                                      cb=lambda: self._try(m)), False, False, 0)
        c.pack_start(self._hero(AppIcon(m.icon, m.gradient, 72), m.name, m.description, en,
                                actions if actions.get_children() else None), False, False, 0)
        if not self.app.module_available(m):
            c.pack_start(self._wayland_box(), False, False, 8)
        for problem in m.check():
            b = Gtk.Box()
            b.get_style_context().add_class("warning-box")
            b.pack_start(label(problem, "caption", wrap=True), True, True, 0)
            c.pack_start(b, False, False, 6)
        if m.actions:
            c.pack_start(section_title("Shortcuts"), False, False, 0)
            c.pack_start(card(*[self._shortcut_row(m, a) for a in m.actions]), False, False, 0)
        for g in m.schema():
            title = section_title(g.title)
            c.pack_start(title, False, False, 0)
            rows = []
            if g.desc:
                d = label(g.desc, "dim", "caption", wrap=True)
                d.set_margin_start(6)
                d.set_margin_bottom(8)
                c.pack_start(d, False, False, 0)
                if g.when:
                    self.visibility.append((d, m.id, g.when))
            for f in g.fields:
                w = self._field(m, f)
                rows.append(w)
                if f.when:
                    self.visibility.append((w, m.id, f.when))
            crd = card()
            for i, w in enumerate(rows):
                if i:
                    sep = glass.separator()
                    crd.pack_start(sep, False, False, 0)
                    w.sep = sep
                crd.pack_start(w, False, False, 0)
            c.pack_start(crd, False, False, 0)
            if g.when:
                self.visibility.append((title, m.id, g.when))
                self.visibility.append((crd, m.id, g.when))
        extra = m.extra_page()
        if extra is not None:
            c.pack_start(extra, False, False, 0)
        return page

    def _switch(self, section, key):
        sw = Gtk.Switch(active=bool(self.app.config.get(section, key)))
        sw.connect("notify::active", lambda s, _p: self.app.config.set(section, key, s.get_active()))
        return sw

    def _field(self, m, f):
        cfg = self.app.config
        get = lambda: cfg.get(m.id, f.key)          # noqa: E731
        put = lambda v: cfg.set(m.id, f.key, v)      # noqa: E731
        if f.kind == "info":
            b = Gtk.Box()
            b.get_style_context().add_class("card-row")
            b.pack_start(label(f.text, "dim", "caption", wrap=True), True, True, 0)
            return b
        if f.kind == "switch":
            ctl = self._switch(m.id, f.key)
        elif f.kind == "choice":
            opts = f.opts.get("options", [])
            if f.opts.get("style") == "segmented":
                ctl = Segmented(opts, get(), put)
            else:
                ctl = Gtk.ComboBoxText()
                for val, text in opts:
                    ctl.append(str(val), text)
                ctl.set_active_id(str(get()))
                vals = {str(v): v for v, _t in opts}
                ctl.connect("changed", lambda cb: cb.get_active_id() is not None and put(vals[cb.get_active_id()]))
        elif f.kind == "number":
            digits = f.opts.get("digits", 0)
            adj = Gtk.Adjustment(value=get(), lower=f.opts.get("min", 0), upper=f.opts.get("max", 100),
                                 step_increment=f.opts.get("step", 1), page_increment=f.opts.get("step", 1) * 10)
            spin = Gtk.SpinButton(adjustment=adj, digits=digits)
            spin.set_value(get())
            spin.connect("value-changed",
                         lambda s: put(round(s.get_value(), digits) if digits else int(s.get_value())))
            ctl = Gtk.Box(spacing=6)
            ctl.pack_start(spin, False, False, 0)
            if f.opts.get("unit"):
                ctl.pack_start(label(f.opts["unit"], "dim", "caption"), False, False, 0)
        elif f.kind == "slider":
            digits = f.opts.get("digits", 0)
            sc = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, f.opts.get("min", 0),
                                          f.opts.get("max", 100), f.opts.get("step", 1))
            sc.set_value(get())
            sc.set_digits(digits)
            sc.set_draw_value(False)
            sc.set_size_request(190, -1)
            unit = f.opts.get("unit", "")
            val = label("", "dim", "caption", "numeric")
            val.set_width_chars(7)
            val.set_xalign(1)

            def show(s, val=val):
                v = s.get_value()
                val.set_text((f"{v:.{digits}f}" if digits else f"{v:.0f}") + unit)
            sc.connect("value-changed", lambda s: (show(s), put(round(s.get_value(), digits) if digits
                                                                else int(round(s.get_value())))))
            show(sc)
            ctl = Gtk.Box(spacing=6)
            ctl.pack_start(sc, False, False, 0)
            ctl.pack_start(val, False, False, 0)
        elif f.kind == "color":
            ctl = ColorButton(get(), put, alpha=f.opts.get("alpha", False), title=f.label)
        elif f.kind in ("text", "datetime"):
            if f.opts.get("multiline"):
                return self._textarea(f, get, put, lines=False)
            ctl = Gtk.Entry()
            ctl.set_text(str(get() or ""))
            ctl.set_placeholder_text(f.opts.get("placeholder", "YYYY-MM-DD HH:MM" if f.kind == "datetime" else ""))
            ctl.set_width_chars(f.opts.get("width", 22))
            if f.opts.get("mono"):
                ctl.get_style_context().add_class("mono")
            if f.opts.get("password"):
                ctl.set_visibility(False)
            ctl.connect("changed", lambda e: put(e.get_text()))
        elif f.kind == "path":
            ctl = Gtk.Box(spacing=6)
            ent = Gtk.Entry()
            ent.set_text(str(get() or ""))
            ent.set_width_chars(24)
            ent.connect("changed", lambda e: put(e.get_text()))

            def browse(ent=ent):
                folder = f.opts.get("folder", False)
                dlg = Gtk.FileChooserNative.new(f.label, self, Gtk.FileChooserAction.SELECT_FOLDER if folder
                                                else Gtk.FileChooserAction.OPEN, "Choose", None)
                if dlg.run() == Gtk.ResponseType.ACCEPT:
                    ent.set_text(dlg.get_filename())
            ctl.pack_start(ent, False, False, 0)
            ctl.pack_start(button(None, "folder-open-symbolic", "small", tooltip="Browse", cb=browse), False, False, 0)
        elif f.kind == "lines":
            return self._textarea(f, get, put, lines=True)
        else:
            ctl = label(f"(unsupported field {f.kind})", "faint")
        return row(f.label, f.desc, ctl)

    def _textarea(self, f, get, put, lines):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        box.get_style_context().add_class("card-row")
        box.pack_start(label(f.label), False, False, 0)
        if f.desc:
            box.pack_start(label(f.desc, "dim", "caption", wrap=True), False, False, 0)
        tv = Gtk.TextView()
        tv.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
        tv.set_left_margin(8)
        tv.set_right_margin(8)
        tv.set_top_margin(6)
        tv.set_bottom_margin(6)
        if f.opts.get("mono", True):
            tv.get_style_context().add_class("mono")
        val = get()
        tv.get_buffer().set_text("\n".join(val) if lines else (val or ""))
        frame = Gtk.Box()
        frame.get_style_context().add_class("editor")
        sw = scrolled(tv)
        sw.set_size_request(-1, f.opts.get("height", 96))
        frame.pack_start(sw, True, True, 0)
        box.pack_start(frame, False, False, 0)

        def changed(buf):
            text = buf.get_text(buf.get_start_iter(), buf.get_end_iter(), False)
            put([ln.strip() for ln in text.splitlines() if ln.strip()] if lines else text)
        tv.get_buffer().connect("changed", changed)
        return box

    # ── reacting to setting changes ───────────────────────────────────
    def _config_changed(self, section, key, value):
        if key == "enabled":
            r = self.nav_rows.get(section)
            if r is not None and r.module is not None:
                self._update_dot(r)
            if section in getattr(self, "tiles", {}):
                sw = self.tiles[section][0]
                if sw.get_active() != bool(value):
                    sw.set_active(bool(value))
        self._apply_visibility()

    def _apply_visibility(self):
        cfg = self.app.config
        for w, section, when in self.visibility:
            ok = True
            for k, v in when.items():
                cur = cfg.get(section, k)
                ok = ok and (cur in v if isinstance(v, (tuple, list)) else cur == v)
            w.set_visible(ok)
            sep = getattr(w, "sep", None)
            if sep is not None:
                sep.set_visible(ok)
