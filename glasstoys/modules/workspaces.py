"""Workspaces: save a set of apps with their window positions and bring them all back in one go."""

import os
import re
import shlex
import subprocess
import time
import uuid

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
gi.require_version("Wnck", "3.0")
from gi.repository import Gdk, Gio, GLib, Gtk, Pango, Wnck

from .. import capture, glass, util, wm
from ..config import DATA_DIR, atomic_write_json, load_json
from ..glass import AppIcon, button, label, scrolled
from .base import Action, Group, Info, Module, Number, Switch

STORE = os.path.join(DATA_DIR, "workspaces.json")
PALETTE = [(0.04, 0.52, 1.0), (1.0, 0.62, 0.04), (0.19, 0.82, 0.35), (1.0, 0.18, 0.55), (0.69, 0.32, 0.87),
           (0.39, 0.82, 1.0), (1.0, 0.84, 0.04), (1.0, 0.27, 0.23)]


def strip_field_codes(cmd):
    return [a for a in shlex.split(cmd) if not (len(a) == 2 and a.startswith("%"))]


def app_icon_widget(entry, size=24):
    gicon = None
    if entry.get("app_id"):
        info = Gio.DesktopAppInfo.new(entry["app_id"])
        if info is not None:
            gicon = info.get_icon()
    if gicon is None and entry.get("icon"):
        gicon = Gio.ThemedIcon.new(entry["icon"])
    img = Gtk.Image.new_from_gicon(gicon or Gio.ThemedIcon.new("application-x-executable"), Gtk.IconSize.DND)
    img.set_pixel_size(size)
    return img


class CaptureBar(glass.GlassWindow):
    """Floating bar shown while the user arranges windows before capturing."""

    def __init__(self, module, on_capture, on_cancel):
        super().__init__(kind="popup", radius=22, shadow=26, header=False)
        self.set_keep_above(True)
        self.set_skip_taskbar_hint(True)
        self.set_type_hint(Gdk.WindowTypeHint.UTILITY)
        self.set_accept_focus(True)
        box = Gtk.Box(spacing=12)
        for side in ("start", "end", "top", "bottom"):
            getattr(box, f"set_margin_{side}")(12)
        box.pack_start(AppIcon(module.icon, module.gradient, 32), False, False, 0)
        t = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        t.pack_start(label("Arrange your apps", "heading"), False, False, 0)
        t.pack_start(label("Open and place the windows you want, then capture.", "dim", "caption"), False, False, 0)
        box.pack_start(t, False, False, 0)
        box.pack_start(button("Cancel", None, "small", "pill", cb=lambda: (self.destroy(), on_cancel())), False, False, 0)
        box.pack_start(button("Capture", "camera-photo-symbolic", "accent", "small", "pill",
                              cb=lambda: (self.destroy(), GLib.timeout_add(250, lambda: (on_capture(), False)[1]))),
                       False, False, 0)
        self.add(box)
        self.outer.show_all()
        _m, nat = self.get_preferred_size()
        mon = capture.monitor_at_pointer()
        gw = nat.width - 2 * self.margin
        self.capture_backdrop((mon["x"], mon["y"], mon["width"], 160))
        self.move_glass(mon["x"] + (mon["width"] - gw) // 2, mon["y"] + 44)
        self.fade_in(dy=-10)


class LaunchStatus(glass.GlassWindow):
    def __init__(self, module, ws):
        super().__init__(kind="popup", radius=22, shadow=28, header=False)
        self.set_keep_above(True)
        self.set_skip_taskbar_hint(True)
        self.set_accept_focus(False)
        self.set_type_hint(Gdk.WindowTypeHint.NOTIFICATION)
        self.rows = []
        self.on_cancel = None
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        for side in ("start", "end", "top", "bottom"):
            getattr(box, f"set_margin_{side}")(14)
        head = Gtk.Box(spacing=10)
        head.pack_start(AppIcon(module.icon, module.gradient, 28), False, False, 0)
        head.pack_start(label(f"Launching {ws['name']}", "heading", ellipsize=True), True, True, 0)
        head.pack_end(button(None, "window-close-symbolic", "flat", "circular", "dim", tooltip="Cancel",
                             cb=lambda: self.on_cancel and self.on_cancel()), False, False, 0)
        box.pack_start(head, False, False, 0)
        for app in ws["apps"]:
            r = Gtk.Box(spacing=10)
            r.pack_start(app_icon_widget(app, 20), False, False, 0)
            r.pack_start(label(app.get("name") or app.get("wm_class") or "App", ellipsize=True), True, True, 0)
            st = Gtk.Stack()
            sp = Gtk.Spinner()
            sp.start()
            st.add_named(sp, "busy")
            st.add_named(glass.icon_image("emblem-ok-symbolic", 16, "success-text"), "ok")
            st.add_named(glass.icon_image("dialog-error-symbolic", 16, "danger-text"), "fail")
            r.pack_end(st, False, False, 0)
            self.rows.append(st)
            box.pack_start(r, False, False, 0)
        self.add(box)
        self.set_glass_size(320, -1)
        self.outer.show_all()
        _m, nat = self.get_preferred_size()
        mon = capture.monitor_at_pointer()
        wa = mon["workarea"]
        gw, gh = 320, nat.height - 2 * self.margin
        self.capture_backdrop((wa.x + wa.width - gw - 24, wa.y + 24, gw, gh))
        self.move_glass(wa.x + wa.width - gw - 24, wa.y + 24)
        self.fade_in(dy=-8)

    def set_state(self, i, state):
        if 0 <= i < len(self.rows):
            self.rows[i].set_visible_child_name(state)


class Launcher:
    """Starts a workspace's apps and places their windows as they appear."""

    def __init__(self, module, ws, show_status=True, done=None):
        self.m, self.ws, self.done_cb = module, ws, done
        self.x11 = module.app.x11
        self.pending = list(range(len(ws["apps"])))
        self.results = {}
        self.claimed = set()
        self.scr = wm.screen()
        self.before = {w.get_xid() for w in self.scr.get_windows() or []}
        self.status = LaunchStatus(module, ws) if show_status else None
        if self.status:
            self.status.on_cancel = self.cancel
        self.handler = self.scr.connect("window-opened", self._opened)
        self.timeout = GLib.timeout_add_seconds(int(module.s("timeout")), self._timeout)
        self.finished = False
        self.start()

    def start(self):
        apps = self.ws["apps"]
        if self.ws.get("move_existing"):
            for i, app in enumerate(apps):
                w = self._find_existing(app)
                if w is not None:
                    self._place(i, w)
        for i, app in enumerate(apps):
            if i in self.results:
                continue
            try:
                self._launch(app)
            except Exception as e:
                print("workspaces: launch failed:", e, flush=True)
                self._mark(i, "fail")
        self._check_done()

    def _find_existing(self, app):
        cls = (app.get("wm_class") or "").lower()
        for w in wm.app_windows(include_minimized=True, all_workspaces=True):
            if w.get_xid() in self.claimed:
                continue
            if cls and (w.get_class_group_name() or "").lower() == cls:
                return w
        return None

    def _launch(self, app):
        args = shlex.split(app.get("args") or "")
        cwd = app.get("cwd") if app.get("cwd") and os.path.isdir(app.get("cwd")) else os.path.expanduser("~")
        info = Gio.DesktopAppInfo.new(app["app_id"]) if app.get("app_id") else None
        if info is not None and not args:
            ctx = Gdk.Display.get_default().get_app_launch_context()
            util.launch_app(info, [], ctx)
            return
        if info is not None:
            argv = strip_field_codes(info.get_commandline() or info.get_executable()) + args
        else:
            argv = list(app.get("cmdline") or []) + args
        if not argv:
            raise RuntimeError("no command to start this app")
        subprocess.Popen(argv, cwd=cwd, start_new_session=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def _opened(self, _scr, w):
        if self.finished or w.get_xid() in self.before or w.get_xid() in self.claimed:
            return
        if not wm.is_app_window(w, include_minimized=True, all_workspaces=True):
            return
        cls = (w.get_class_group_name() or "").lower()
        inst = (w.get_class_instance_name() or "").lower()
        for i in self.pending:
            app = self.ws["apps"][i]
            want = (app.get("wm_class") or "").lower()
            if want and want in (cls, inst):
                self._place(i, w)
                break
        self._check_done()

    def _place(self, i, w):
        self.claimed.add(w.get_xid())
        if i in self.pending:
            self.pending.remove(i)
        app = self.ws["apps"][i]

        def apply():
            try:
                ws_index = app.get("workspace")
                if ws_index is not None and ws_index >= 0:
                    target = self.scr.get_workspace(ws_index)
                    if target is not None and w.get_workspace() != target:
                        w.move_to_workspace(target)
                if app.get("state") in ("maximized", "fullscreen"):
                    if w.is_minimized():
                        w.unminimize(Gtk.get_current_event_time())
                    wm.move_resize(w, app["x"], app["y"], app["w"], app["h"], self.x11)
                    w.maximize()
                    if app["state"] == "fullscreen":
                        w.set_fullscreen(True)
                else:
                    wm.move_resize(w, app["x"], app["y"], app["w"], app["h"], self.x11)
                    if app.get("state") == "minimized":
                        w.minimize()
                if app.get("above"):
                    w.make_above()
            except Exception as e:
                print("workspaces: placing failed:", e, flush=True)
            return False
        apply()
        # some apps (browsers, Electron) restore their own geometry right after mapping
        for delay in (400, 1200):
            GLib.timeout_add(delay, apply)
        self._mark(i, "ok")

    def _mark(self, i, state):
        self.results[i] = state
        if i in self.pending:
            self.pending.remove(i)
        if self.status:
            self.status.set_state(i, state)

    def _check_done(self):
        if not self.pending and not self.finished:
            self._finish()

    def _timeout(self):
        self.timeout = 0
        for i in list(self.pending):
            self._mark(i, "fail")
        self._finish()
        return False

    def cancel(self):
        self.pending = []
        self._finish()

    def _finish(self):
        if self.finished:
            return
        self.finished = True
        try:
            self.scr.disconnect(self.handler)
        except TypeError:
            pass
        if self.timeout:
            GLib.source_remove(self.timeout)
        ok = sum(1 for v in self.results.values() if v == "ok")
        if self.status:
            GLib.timeout_add(1500, lambda: (self.status.fade_out(self.status.destroy), False)[1])
        if self.done_cb:
            self.done_cb(ok, len(self.ws["apps"]))


class Preview(Gtk.DrawingArea):
    """Miniature of the monitors with each app's window rectangle."""

    def __init__(self, ws, height=170):
        super().__init__()
        self.ws = ws
        self.hover = None
        self.set_size_request(-1, height)
        self.connect("draw", self._draw)

    def _draw(self, _w, cr):
        a = self.get_allocation()
        mons = capture.monitors()
        minx = min(m["x"] for m in mons)
        miny = min(m["y"] for m in mons)
        maxx = max(m["x"] + m["width"] for m in mons)
        maxy = max(m["y"] + m["height"] for m in mons)
        k = min((a.width - 20) / (maxx - minx), (a.height - 20) / (maxy - miny))
        ox = (a.width - (maxx - minx) * k) / 2
        oy = (a.height - (maxy - miny) * k) / 2
        for m in mons:
            glass.rounded_rect(cr, ox + (m["x"] - minx) * k, oy + (m["y"] - miny) * k, m["width"] * k, m["height"] * k, 8)
            cr.set_source_rgba(0, 0, 0, 0.28)
            cr.fill_preserve()
            cr.set_source_rgba(1, 1, 1, 0.18)
            cr.set_line_width(1)
            cr.stroke()
        from gi.repository import PangoCairo
        for i, app in enumerate(self.ws["apps"]):
            if app.get("state") == "minimized":
                continue
            col = PALETTE[i % len(PALETTE)]
            x, y = ox + (app["x"] - minx) * k, oy + (app["y"] - miny) * k
            w, h = app["w"] * k, app["h"] * k
            glass.rounded_rect(cr, x + 1, y + 1, w - 2, h - 2, 5)
            cr.set_source_rgba(*col, 0.32)
            cr.fill_preserve()
            cr.set_source_rgba(*col, 0.95)
            cr.set_line_width(1.5)
            cr.stroke()
            layout = PangoCairo.create_layout(cr)
            layout.set_font_description(Pango.FontDescription.from_string("Sans Bold 8"))
            layout.set_width(int(max(10, w - 10) * Pango.SCALE))
            layout.set_ellipsize(Pango.EllipsizeMode.END)
            layout.set_text(app.get("name") or "", -1)
            cr.move_to(x + 6, y + 4)
            cr.set_source_rgba(1, 1, 1, 0.95)
            PangoCairo.show_layout(cr, layout)


class Editor(glass.GlassWindow):
    def __init__(self, module):
        super().__init__(kind="app", radius=26, shadow=34, title="Workspaces")
        self.m = module
        self.set_wmclass("glasstoys-workspaces", "GlassToys")
        self.set_glass_size(1060, 700)
        self.set_position(Gtk.WindowPosition.CENTER)
        self.current = None
        self.header.title.set_text("Workspaces")
        self.header.end.pack_start(button("New workspace", "list-add-symbolic", "accent", "small", "pill",
                                          cb=self.new_workspace), False, False, 0)
        root = Gtk.Box(spacing=16)
        root.set_margin_start(18)
        root.set_margin_end(18)
        root.set_margin_bottom(18)
        left = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        left.get_style_context().add_class("card")
        left.set_size_request(300, -1)
        self.list = Gtk.ListBox()
        self.list.connect("row-selected", lambda _l, r: r is not None and self.show_ws(r.ws))
        left.pack_start(scrolled(self.list), True, True, 0)
        root.pack_start(left, False, False, 0)
        self.detail = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        root.pack_start(scrolled(self.detail), True, True, 0)
        self.body.pack_start(root, True, True, 0)
        self.connect("delete-event", lambda *_: (self.fade_out(self.hide), True)[1])
        self.connect("key-press-event", lambda _w, e: (e.keyval == Gdk.KEY_Escape and not isinstance(self.get_focus(), Gtk.Entry)
                                                       and (self.close() or True)) or False)
        self.reload()

    def reload(self, select_id=None):
        for ch in self.list.get_children():
            self.list.remove(ch)
        for ws in self.m.items:
            self.list.add(self._ws_row(ws))
        self.list.show_all()
        rows = self.list.get_children()
        target = next((r for r in rows if select_id and r.ws["id"] == select_id), rows[0] if rows else None)
        if target is not None:
            self.list.select_row(target)
        else:
            self._empty()

    def _ws_row(self, ws):
        r = Gtk.ListBoxRow()
        r.get_style_context().add_class("nav")
        r.ws = ws
        b = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        b.set_margin_top(6)
        b.set_margin_bottom(6)
        top = Gtk.Box(spacing=8)
        top.pack_start(label(ws["name"], "heading", ellipsize=True), True, True, 0)
        go = button(None, "media-playback-start-symbolic", "flat", "circular", tooltip="Launch",
                    cb=lambda ws=ws: self.m.launch(ws))
        top.pack_end(go, False, False, 0)
        b.pack_start(top, False, False, 0)
        icons = Gtk.Box(spacing=4)
        for app in ws["apps"][:8]:
            icons.pack_start(app_icon_widget(app, 18), False, False, 0)
        if len(ws["apps"]) > 8:
            icons.pack_start(label(f"+{len(ws['apps']) - 8}", "faint", "small"), False, False, 0)
        b.pack_start(icons, False, False, 0)
        last = ws.get("last_launched")
        b.pack_start(label(f"{len(ws['apps'])} apps · " + (f"launched {time.strftime('%-d %b %H:%M', time.localtime(last))}"
                                                            if last else "never launched"), "faint", "small"), False, False, 0)
        r.add(b)
        return r

    def _clear(self):
        for ch in self.detail.get_children():
            self.detail.remove(ch)

    def _empty(self):
        self._clear()
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        box.set_valign(Gtk.Align.CENTER)
        box.set_vexpand(True)
        box.pack_start(AppIcon(self.m.icon, self.m.gradient, 72), False, False, 0)
        box.pack_start(label("No workspaces yet", "title-2", xalign=0.5), False, False, 0)
        box.pack_start(label("Open the apps you use together, place their windows, then capture them as a "
                             "workspace. Launch it any time to get everything back where it was.",
                             "dim", xalign=0.5, wrap=True), False, False, 0)
        b = button("Capture a workspace", "camera-photo-symbolic", "accent", "pill", cb=self.new_workspace)
        b.set_halign(Gtk.Align.CENTER)
        box.pack_start(b, False, False, 8)
        self.detail.pack_start(box, True, True, 0)
        self.detail.show_all()

    def show_ws(self, ws):
        self.current = ws
        self._clear()
        d = self.detail
        top = Gtk.Box(spacing=10)
        name = Gtk.Entry()
        name.set_text(ws["name"])
        name.get_style_context().add_class("title-2")
        name.connect("changed", lambda e: (ws.__setitem__("name", e.get_text()), self.m.save()))
        top.pack_start(name, True, True, 0)
        top.pack_end(button("Launch", "media-playback-start-symbolic", "accent", "pill", cb=lambda: self.m.launch(ws)),
                     False, False, 0)
        d.pack_start(top, False, False, 0)
        prev = Preview(ws)
        pc = glass.card(prev)
        d.pack_start(pc, False, False, 0)
        opts = []
        sw = Gtk.Switch(active=bool(ws.get("move_existing")))
        sw.connect("notify::active", lambda s, _p: (ws.__setitem__("move_existing", s.get_active()), self.m.save()))
        opts.append(self._row("Move existing windows", "Reuse windows that are already open instead of opening "
                              "new copies.", sw))
        sc = Gtk.Box(spacing=6)
        sc.pack_start(button("Desktop shortcut", "user-desktop-symbolic", "small",
                             tooltip="Add a launcher to the app grid and the desktop",
                             cb=lambda: self.m.create_shortcut(ws)), False, False, 0)
        opts.append(self._row("Shortcut", f"Or run: glasstoys workspaces launch \"{ws['name']}\"", sc))
        d.pack_start(glass.card(*opts), False, False, 0)
        d.pack_start(label("APPS", "section"), False, False, 4)
        rows = [self._app_row(ws, i, app, prev) for i, app in enumerate(ws["apps"])]
        if rows:
            d.pack_start(glass.card(*rows), False, False, 0)
        bottom = Gtk.Box(spacing=8)
        bottom.pack_start(button("Capture again", "camera-photo-symbolic", "small", "pill",
                                 cb=lambda: self.recapture(ws)), False, False, 0)
        bottom.pack_end(button("Delete workspace", "edit-delete-symbolic", "destructive", "small", "pill",
                               cb=lambda: self.delete(ws)), False, False, 0)
        d.pack_start(bottom, False, False, 6)
        d.show_all()

    @staticmethod
    def _row(title, desc, ctl):
        r = Gtk.Box(spacing=12)
        r.get_style_context().add_class("card-row")
        t = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        t.pack_start(label(title), False, False, 0)
        t.pack_start(label(desc, "dim", "caption", wrap=True), False, False, 0)
        r.pack_start(t, True, True, 0)
        ctl.set_valign(Gtk.Align.CENTER)
        r.pack_end(ctl, False, False, 0)
        return r

    def _app_row(self, ws, i, app, prev):
        r = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        r.get_style_context().add_class("card-row")
        top = Gtk.Box(spacing=10)
        dot = Gtk.DrawingArea()
        dot.set_size_request(6, 26)
        col = PALETTE[i % len(PALETTE)]
        dot.connect("draw", lambda _w, cr: (glass.rounded_rect(cr, 0, 0, 6, 26, 3), cr.set_source_rgb(*col), cr.fill()))
        top.pack_start(dot, False, False, 0)
        top.pack_start(app_icon_widget(app, 26), False, False, 0)
        t = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        t.pack_start(label(app.get("name") or app.get("wm_class") or "App", "heading", ellipsize=True), False, False, 0)
        t.pack_start(label(app.get("title") or "", "faint", "small", ellipsize=True), False, False, 0)
        top.pack_start(t, True, True, 0)
        state = Gtk.ComboBoxText()
        for v, text in (("normal", "Normal"), ("maximized", "Maximised"), ("minimized", "Minimised"),
                        ("fullscreen", "Full screen")):
            state.append(v, text)
        state.set_active_id(app.get("state") or "normal")
        state.connect("changed", lambda c: (app.__setitem__("state", c.get_active_id()), self.m.save(), prev.queue_draw()))
        top.pack_end(button(None, "list-remove-symbolic", "flat", "circular", "dim", tooltip="Remove from workspace",
                            cb=lambda: (ws["apps"].remove(app), self.m.save(), self.show_ws(ws), self._refresh_row(ws))),
                     False, False, 0)
        top.pack_end(state, False, False, 0)
        r.pack_start(top, False, False, 0)
        geo = Gtk.Box(spacing=6)
        geo.set_margin_start(16)
        for key, lab in (("x", "X"), ("y", "Y"), ("w", "Width"), ("h", "Height")):
            geo.pack_start(label(lab, "faint", "small"), False, False, 0)
            adj = Gtk.Adjustment(value=app[key], lower=-10000 if key in "xy" else 50, upper=20000, step_increment=10,
                                 page_increment=100)
            sp = Gtk.SpinButton(adjustment=adj)
            sp.set_width_chars(5)
            sp.connect("value-changed", lambda s, key=key: (app.__setitem__(key, int(s.get_value())), self.m.save(),
                                                            prev.queue_draw()))
            geo.pack_start(sp, False, False, 0)
        args = Gtk.Entry(placeholder_text="Extra command-line arguments")
        args.set_text(app.get("args") or "")
        args.connect("changed", lambda e: (app.__setitem__("args", e.get_text()), self.m.save()))
        geo.pack_start(args, True, True, 6)
        r.pack_start(geo, False, False, 0)
        return r

    def _refresh_row(self, ws):
        self.reload(select_id=ws["id"])

    def new_workspace(self):
        self.hide()
        CaptureBar(self.m, lambda: self._captured(None), lambda: self.present_editor())

    def recapture(self, ws):
        self.hide()
        CaptureBar(self.m, lambda: self._captured(ws), lambda: self.present_editor())

    def _captured(self, ws):
        apps = self.m.capture_layout()
        if ws is None:
            ws = self.m.add(f"Workspace {len(self.m.items) + 1}", apps)
        else:
            ws["apps"] = apps
            self.m.save()
        self.present_editor()
        self.reload(select_id=ws["id"])
        self.m.osd(f"Captured {len(apps)} app{'s' if len(apps) != 1 else ''}", ws["name"], icon="camera-photo-symbolic")

    def present_editor(self):
        if not self.get_visible():
            self.fade_in()
        self.present()

    def delete(self, ws):
        dlg = Gtk.MessageDialog(transient_for=self, modal=True, message_type=Gtk.MessageType.QUESTION,
                                buttons=Gtk.ButtonsType.NONE, text=f"Delete “{ws['name']}”?")
        dlg.format_secondary_text("The apps aren't affected; only this saved layout is removed.")
        dlg.add_button("Cancel", Gtk.ResponseType.CANCEL)
        dlg.add_button("Delete", Gtk.ResponseType.OK).get_style_context().add_class("destructive-action")
        if dlg.run() == Gtk.ResponseType.OK:
            self.m.remove(ws)
            self.reload()
        dlg.destroy()


class Workspaces(Module):
    id = "workspaces"
    name = "Workspaces"
    icon = "view-dual-symbolic"
    gradient = "yellow"
    summary = "Save sets of apps with their window layout and launch them together."
    description = ("Capture the apps you have open and exactly where their windows sit, then relaunch the whole "
                   "set with one click, a shortcut, the Command Palette or a desktop launcher. Each app goes "
                   "back to its position, size, state and workspace.")
    actions = [Action("editor", "Open the Workspaces editor", "<Control><Super>grave"),
               Action("capture", "Capture the current layout", "")]

    def __init__(self, app):
        super().__init__(app)
        self.items = load_json(STORE, {"workspaces": []}).get("workspaces", [])
        self.editor = None

    def schema(self):
        return [Group("Launching", [
            Number("timeout", "Give up waiting after", 30, "How long to wait for slow apps to open their windows.",
                   min=5, max=300, unit="s"),
            Switch("show_status", "Show launch progress", True),
            Switch("all_workspaces", "Capture windows on every GNOME workspace", False,
                   "Off captures only the workspace you're on."),
            Info("Each app is matched by its window class. Apps that restore their own window positions "
                 "(browsers, Electron apps) are nudged back into place a moment after they appear."),
        ])]

    def save(self):
        atomic_write_json(STORE, {"workspaces": self.items})

    def add(self, name, apps):
        ws = dict(id=uuid.uuid4().hex[:10], name=name, apps=apps, created=time.time(), last_launched=None,
                  move_existing=False)
        self.items.append(ws)
        self.save()
        return ws

    def remove(self, ws):
        self.items = [w for w in self.items if w["id"] != ws["id"]]
        self.save()
        for p in self._shortcut_paths(ws):
            try:
                os.unlink(p)
            except OSError:
                pass

    def find(self, name):
        name_l = (name or "").strip().lower()
        hits = [w for w in self.items if w["name"].lower() == name_l or w["id"] == name]
        return hits[0] if hits else None

    def capture_layout(self):
        x11 = self.app.x11
        scr = wm.screen()
        out = []
        for w in reversed(wm.app_windows(include_minimized=True, all_workspaces=self.s("all_workspaces"))):
            info = wm.desktop_app_for(w)
            x, y, ww, hh = wm.visible_rect(w, x11)
            pid = w.get_pid()
            ws = w.get_workspace()
            cls = w.get_class_group_name() or ""
            cmdline = wm.proc_cmdline(pid) if pid else []
            if info is not None and cmdline and len(cmdline) > 1 and \
                    re.match(r"^(python[\d.]*|node|java|ruby|perl|bash|sh|gjs|gjs-console|electron\d*)$",
                             os.path.basename(cmdline[0])):
                info = None      # a script run by an interpreter: relaunch the exact command, not the REPL
            state = ("fullscreen" if w.is_fullscreen() else "maximized" if w.is_maximized() else
                     "minimized" if w.is_minimized() else "normal")
            out.append(dict(app_id=info.get_id() if info else None,
                            name=(info.get_display_name() if info else None) or cls or w.get_name(),
                            icon=None, wm_class=cls, title=w.get_name(), x=x, y=y, w=ww, h=hh, state=state,
                            above=w.is_above(), workspace=ws.get_number() if ws is not None else -1,
                            cmdline=cmdline, cwd=wm.proc_cwd(pid) if pid else None,
                            args=""))
        return out

    def launch(self, ws, done=None):
        ws["last_launched"] = time.time()
        self.save()
        if self.editor is not None and self.editor.get_visible():
            self.editor.fade_out(self.editor.hide)

        def finished(ok, total):
            if not self.s("show_status"):
                self.osd(f"{ws['name']} is ready" if ok == total else f"{ok} of {total} apps placed", None)
            if done:
                done(ok, total)
        Launcher(self, ws, show_status=self.s("show_status"), done=finished)
        return True

    def _shortcut_paths(self, ws):
        base = f"glasstoys-workspace-{ws['id']}.desktop"
        desktop = GLib.get_user_special_dir(GLib.UserDirectory.DIRECTORY_DESKTOP) or os.path.expanduser("~/Desktop")
        return [os.path.join(os.path.expanduser("~/.local/share/applications"), base), os.path.join(desktop, base)]

    def create_shortcut(self, ws):
        from ..app import launcher_argv
        cmd = " ".join(shlex.quote(a) for a in launcher_argv()) + f" workspaces launch {shlex.quote(ws['name'])}"
        text = (f"[Desktop Entry]\nType=Application\nName={ws['name']}\nComment=Launch the {ws['name']} workspace\n"
                f"Exec={cmd}\nIcon=view-dual\nTerminal=false\nCategories=Utility;\n")
        for p in self._shortcut_paths(ws):
            if not os.path.isdir(os.path.dirname(p)):
                continue
            with open(p, "w") as f:
                f.write(text)
            os.chmod(p, 0o755)
            subprocess.run(["gio", "set", p, "metadata::trusted", "true"], stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL)
        self.osd("Shortcut created", f"Find “{ws['name']}” in your apps and on the desktop",
                 icon="user-desktop-symbolic")

    def launcher_items(self):
        return [(f"Launch {ws['name']}", f"Workspace · {len(ws['apps'])} apps", self.icon,
                 lambda ws=ws: self.launch(ws)) for ws in self.items]

    def tray_items(self):
        from .. import tray
        items = [tray.MenuItem(ws["name"], lambda ws=ws: self.launch(ws)) for ws in self.items]
        if items:
            items.append(tray.separator())
        items.append(tray.MenuItem("Edit workspaces…", self.do_editor))
        return items

    def status(self):
        n = len(self.items)
        return f"{n} saved" if n else None

    def stop(self):
        if self.editor is not None:
            self.editor.destroy()
            self.editor = None

    # ── actions ──
    def do_editor(self, **_):
        if self.editor is None:
            self.editor = Editor(self)
            self.editor.connect("destroy", lambda *_: setattr(self, "editor", None))
        else:
            self.editor.reload(self.editor.current["id"] if self.editor.current else None)
        self.editor.present_editor()
        return True

    def do_capture(self, name=None, **_):
        apps = self.capture_layout()
        ws = self.find(name) if name else None
        if ws is not None:
            ws["apps"] = apps
            self.save()
        else:
            ws = self.add(name or f"Workspace {len(self.items) + 1}", apps)
        self.osd(f"Captured {len(apps)} apps", ws["name"], icon="camera-photo-symbolic")
        return {"name": ws["name"], "apps": len(apps)}

    def do_list(self, **_):
        return [{"id": w["id"], "name": w["name"], "apps": [a.get("name") for a in w["apps"]]} for w in self.items]

    def do_launch(self, name=None, value=None, **_):
        ws = self.find(name or value)
        if ws is None:
            raise ValueError(f"no workspace called '{name or value}'")
        self.launch(ws)
        return f"Launching {ws['name']} ({len(ws['apps'])} apps)"
