"""Always on Top: pin any window above the others, with a glowing border and adjustable opacity."""

import gi

gi.require_version("Wnck", "3.0")
from gi.repository import Wnck

from .. import glass, util, wm
from .base import Action, Choice, Color, Group, Info, Lines, Module, Number, Slider, Switch


class Border(glass.Overlay):
    """A click-through rounded outline that follows a pinned window."""

    def __init__(self, module, win):
        super().__init__(click_through=True, override=True)
        self.m, self.win = module, win
        self.connect("draw", self._draw)
        self.sig = [win.connect("geometry-changed", lambda *_: self.follow()),
                    win.connect("state-changed", lambda *_: self.follow())]
        self.pulse = 0.0
        self.follow()
        self._intro()

    def _intro(self):
        # a quick bright pulse when the window gets pinned
        def step(t):
            self.pulse = 1 - t
            self.queue_draw()
        glass.animate(520, step, ease=glass.ease_out_cubic)

    def thickness(self):
        return int(self.m.s("thickness"))

    def follow(self):
        w = self.win
        try:
            visible = not w.is_minimized() and w.is_visible_on_workspace(wm.screen().get_active_workspace())
            if w.is_fullscreen() and self.m.s("ignore_fullscreen"):
                visible = False
        except Exception:
            visible = False
        if not visible:
            self.hide()
            return
        x, y, ww, hh = wm.visible_rect(w, self.m.app.x11)
        t = self.thickness() + 6
        self.move(x - t, y - t)
        self.resize(ww + 2 * t, hh + 2 * t)
        if not self.get_visible():
            self.show_all()
        self.queue_draw()

    def _draw(self, _w, cr):
        self.clear(cr)
        a = self.get_allocation()
        th = self.thickness()
        t = th + 6
        if self.m.s("color_mode") == "custom":
            r, g, b = glass.hex_rgb(self.m.s("color"))
        else:
            r, g, b = glass.THEME.accent
        alpha = self.m.s("opacity") / 100
        radius = 12 if self.m.s("rounded") else 0
        x, y, w, h = t - th / 2, t - th / 2, a.width - 2 * t + th, a.height - 2 * t + th
        if self.pulse > 0:
            glass.rounded_rect(cr, x - 2, y - 2, w + 4, h + 4, radius + 2)
            cr.set_source_rgba(r, g, b, 0.45 * self.pulse)
            cr.set_line_width(th + 8 * self.pulse)
            cr.stroke()
        glass.rounded_rect(cr, x, y, w, h, radius + th / 2 if radius else 0)
        cr.set_source_rgba(r, g, b, alpha)
        cr.set_line_width(th)
        cr.stroke()
        return True

    def drop(self):
        for s in self.sig:
            try:
                self.win.disconnect(s)
            except TypeError:
                pass
        self.destroy()


class AlwaysOnTop(Module):
    id = "always_on_top"
    name = "Always on Top"
    icon = "view-pin-symbolic"
    gradient = "pink"
    summary = "Pin a window above all others with one shortcut."
    description = ("Pin the active window so it stays above everything else, marked with a coloured border. "
                   "Press the shortcut again to unpin it. You can also make a pinned window see-through.")
    actions = [Action("toggle", "Pin or unpin the active window", "<Control><Super>t", launcher=False),
               Action("more_opaque", "Make the active window more opaque", "<Shift><Control><Super>equal",
                      launcher=False),
               Action("less_opaque", "Make the active window more transparent", "<Shift><Control><Super>minus",
                      launcher=False),
               Action("unpin_all", "Unpin all windows", "")]

    def __init__(self, app):
        super().__init__(app)
        self.pinned = {}        # xid -> Wnck.Window
        self.borders = {}       # xid -> Border
        self.handlers = []
        self.win_handlers = {}

    def schema(self):
        return [
            Group("Border", [
                Switch("show_border", "Show a border around pinned windows", True),
                Choice("color_mode", "Colour", "accent", style="segmented",
                       options=[("accent", "Accent colour"), ("custom", "Custom")], when={"show_border": True}),
                Color("color", "Custom colour", "#FF9F0A", when={"show_border": True, "color_mode": "custom"}),
                Slider("opacity", "Opacity", 100, min=10, max=100, step=5, unit="%", when={"show_border": True}),
                Number("thickness", "Thickness", 4, min=1, max=16, unit="px", when={"show_border": True}),
                Switch("rounded", "Rounded corners", True, when={"show_border": True}),
            ]),
            Group("Behaviour", [
                Switch("sound", "Play a sound when pinning", False),
                Switch("track_other", "Show the border for windows pinned elsewhere", True,
                       "Also mark windows pinned with GNOME's own “Always on Top” title-bar menu item."),
                Switch("ignore_fullscreen", "Hide the border on full-screen windows", True),
                Slider("opacity_step", "Transparency step", 10, "How much each opacity shortcut changes "
                       "a window.", min=5, max=25, step=5, unit="%"),
                Lines("excluded", "Excluded apps", [], "One per line. Partial matches on the app's name or "
                      "window class, e.g. “zoom” or “org.gnome.Nautilus”."),
            ]),
            Group("Tip", [Info("GNOME's title-bar menu (right-click a title bar) also has “Always on Top”. "
                               "GlassToys adds the shortcut, the border and opacity control.")]),
        ]

    def start(self):
        scr = wm.screen()
        self.handlers = [scr.connect("window-closed", self._closed),
                         scr.connect("window-opened", self._opened),
                         scr.connect("active-workspace-changed", lambda *_: self._refresh_all())]
        for w in scr.get_windows() or []:
            self._watch(w)
            if w.is_above() and self.s("track_other"):
                self._mark(w, announce=False)

    def stop(self):
        scr = wm.screen()
        for h in self.handlers:
            scr.disconnect(h)
        self.handlers = []
        for w, h in list(self.win_handlers.values()):
            try:
                w.disconnect(h)
            except TypeError:
                pass
        self.win_handlers = {}
        for b in self.borders.values():
            b.drop()
        self.borders = {}

    def on_setting(self, key, value):
        if key == "show_border":
            for xid, w in list(self.pinned.items()):
                self._border(w, value)
        elif key == "track_other":
            for w in wm.screen().get_windows() or []:
                if w.is_above() and w.get_xid() not in self.pinned and value:
                    self._mark(w, announce=False)
        for b in self.borders.values():
            b.follow()
            b.queue_draw()

    def status(self):
        n = len(self.pinned)
        return f"{n} window{'s' if n != 1 else ''} pinned" if n else None

    # ── window tracking ──
    def _watch(self, w):
        xid = w.get_xid()
        if xid in self.win_handlers:
            return
        self.win_handlers[xid] = (w, w.connect("state-changed", self._state_changed))

    def _opened(self, _scr, w):
        self._watch(w)

    def _closed(self, _scr, w):
        xid = w.get_xid()
        self.win_handlers.pop(xid, None)
        self.pinned.pop(xid, None)
        b = self.borders.pop(xid, None)
        if b is not None:
            b.drop()

    def _state_changed(self, w, changed, new):
        above = bool(new & Wnck.WindowState.ABOVE)
        xid = w.get_xid()
        if above and xid not in self.pinned and self.s("track_other"):
            self._mark(w, announce=False)
        elif not above and xid in self.pinned:
            self._unmark(w)

    def _refresh_all(self):
        for b in self.borders.values():
            b.follow()

    def _border(self, w, on):
        xid = w.get_xid()
        if on and xid not in self.borders:
            self.borders[xid] = Border(self, w)
        elif not on and xid in self.borders:
            self.borders.pop(xid).drop()

    def _mark(self, w, announce=True):
        self.pinned[w.get_xid()] = w
        self._border(w, self.s("show_border"))

    def _unmark(self, w):
        xid = w.get_xid()
        self.pinned.pop(xid, None)
        self._border(w, False)

    def _excluded(self, w):
        names = " ".join(filter(None, [w.get_name(), w.get_class_group_name(), w.get_class_instance_name(),
                                       (wm.desktop_app_for(w).get_display_name() if wm.desktop_app_for(w) else "")]))
        names = names.lower()
        return any(e.strip().lower() in names for e in self.s("excluded") or [] if e.strip())

    def _target(self):
        w = wm.active_window()
        if w is None or w.get_window_type() not in wm.NORMAL_TYPES or w.get_pid() == __import__("os").getpid():
            return None
        return w

    # ── actions ──
    def do_toggle(self, **_):
        w = self._target()
        if w is None:
            self.osd("No window to pin", "Click a window first", icon="dialog-information-symbolic", gradient="graphite")
            return False
        name = w.get_name() or "Window"
        if w.is_above() or w.get_xid() in self.pinned:
            w.unmake_above()
            self._unmark(w)
            if self.s("sound"):
                util.play_sound("device-removed")
            self.osd("Unpinned", name, icon="view-pin-symbolic", gradient="graphite")
            return "unpinned"
        if self._excluded(w):
            self.osd("Can't pin this app", "It's in your excluded apps list", icon="action-unavailable-symbolic",
                     gradient="graphite")
            return False
        w.make_above()
        self._mark(w)
        if self.s("sound"):
            util.play_sound("device-added")
        self.osd("Pinned on top", name)
        return "pinned"

    def _opacity(self, delta):
        w = self._target()
        if w is None:
            return False
        x = self.app.x11
        cur = x.get_opacity(w.get_xid())
        new = max(0.2, min(1.0, round(cur + delta, 2)))
        x.set_opacity(w.get_xid(), new)
        self.osd(f"Opacity {round(new * 100)}%", w.get_name() or "", icon="view-reveal-symbolic", timeout=900)
        return new

    def do_more_opaque(self, **_):
        return self._opacity(self.s("opacity_step") / 100)

    def do_less_opaque(self, **_):
        return self._opacity(-self.s("opacity_step") / 100)

    def do_unpin_all(self, **_):
        n = 0
        for w in list(self.pinned.values()):
            w.unmake_above()
            self._unmark(w)
            n += 1
        self.osd("Unpinned all windows" if n else "Nothing was pinned", icon="view-pin-symbolic", gradient="graphite")
        return n

    def tray_items(self):
        from .. import tray
        items = [tray.MenuItem("Pin the active window", self.do_toggle)]
        if self.pinned:
            items.append(tray.MenuItem("Unpin all", self.do_unpin_all))
            for w in self.pinned.values():
                items.append(tray.MenuItem(f"📌 {w.get_name()[:40]}", lambda w=w: (w.unmake_above(), self._unmark(w))))
        return items
