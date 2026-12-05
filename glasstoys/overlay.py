"""Full-screen overlays over a frozen screenshot: the base for region selection, the colour
picker loupe and ZoomIt."""

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
gi.require_version("PangoCairo", "1.0")
import cairo
from gi.repository import Gdk, GLib, Gtk, Pango, PangoCairo

from . import capture, glass, wm


class ScreenOverlay(Gtk.Window):
    """Covers the whole X screen with a captured screenshot and grabs the mouse and keyboard."""

    needs_pixels = False      # stream the frozen frame's pixels in the background (Wayland)
    _open = []                # overlays on screen, newest last

    def __init__(self, app, cursor="crosshair", shot=None):
        super().__init__(type=Gtk.WindowType.POPUP)
        self.app = app
        self.cursor_name = cursor
        self.set_app_paintable(True)
        glass.rgba_visual(self)
        self.get_style_context().add_class("glasstoys")
        self.sw, self.sh = capture.screen_size()
        # shot=False: the overlay paints its own background and needs no screenshot.
        # On GNOME Wayland the frozen frame stays inside GNOME Shell (see gshell.Frozen): it is
        # shown beneath this transparent window at once, and real pixels load tile by tile.
        self.frozen = capture.freeze() if shot is None else None
        if shot is False:
            self._shot, self.shot_surface = None, None
        elif self.frozen is not None:
            self._shot, self.shot_surface = None, self.frozen.surface
        else:
            self._shot = shot if shot is not None else capture.grab()
            self.shot_surface = capture.pixbuf_to_surface(self._shot)
        self.move(0, 0)
        self.set_default_size(self.sw, self.sh)
        self.resize(self.sw, self.sh)
        self.add_events(Gdk.EventMask.POINTER_MOTION_MASK | Gdk.EventMask.BUTTON_PRESS_MASK |
                        Gdk.EventMask.BUTTON_RELEASE_MASK | Gdk.EventMask.SCROLL_MASK |
                        Gdk.EventMask.SMOOTH_SCROLL_MASK | Gdk.EventMask.KEY_PRESS_MASK |
                        Gdk.EventMask.KEY_RELEASE_MASK)
        self.connect("draw", self._draw)
        self.connect("motion-notify-event", lambda _w, e: self.on_motion(e))
        self.connect("button-press-event", lambda _w, e: self.on_press(e))
        self.connect("button-release-event", lambda _w, e: self.on_release(e))
        self.connect("scroll-event", lambda _w, e: self.on_scroll(e))
        self.connect("key-press-event", lambda _w, e: self.on_key(e))
        self.connect("key-release-event", lambda _w, e: self.on_key_release(e))
        self.connect("grab-broken-event", lambda *_: self._regrab())
        self.connect("destroy", lambda *_: self in ScreenOverlay._open and ScreenOverlay._open.remove(self))
        self._seat = None
        self._grab_watch = 0
        self._closed = False
        self.mx, self.my = capture.pointer_position()

    @property
    def shot(self):
        """The frozen screenshot as a GdkPixbuf (on Wayland fetched in full on first use)."""
        if self._shot is None and self.frozen is not None:
            self._shot = self.frozen.full()
        return self._shot

    def open(self):
        if self.frozen is not None:
            self.realize()
            self.frozen.show_under(self.get_window())
            if self.needs_pixels:
                self.frozen.load_all_async(lambda *_: self.queue_draw() if not self._closed else None,
                                           center=(self.mx, self.my))
        self.show_all()
        self.present()
        self._grab_tries = 0
        ScreenOverlay._open.append(self)
        GLib.timeout_add(10, self._grab)

    def _grab(self):
        gw = self.get_window()
        if gw is None or self._closed:
            return False
        seat = Gdk.Display.get_default().get_default_seat()
        cur = Gdk.Cursor.new_from_name(gw.get_display(), self.cursor_name) if self.cursor_name else \
            Gdk.Cursor.new_for_display(gw.get_display(), Gdk.CursorType.BLANK_CURSOR)
        st = seat.grab(gw, Gdk.SeatCapabilities.ALL, True, cur, None, None)
        if st == Gdk.GrabStatus.SUCCESS:
            self._seat, self._grab_cursor = seat, cur
            gw.focus(Gdk.CURRENT_TIME)
            self._watch_shell_grab()
            return False
        self._grab_tries += 1
        return self._grab_tries < 60          # GNOME may still hold the keyboard after a hotkey

    def _regrab(self):
        """Something (a GNOME menu, a window popping up) took the grab away: take it back,
        unless a newer GlassToys overlay took it."""
        if self._newest():
            self._seat = None
            self._grab_tries = 0
            GLib.timeout_add(50, self._grab)
        return False

    def _newest(self):
        return not self._closed and bool(ScreenOverlay._open) and ScreenOverlay._open[-1] is self

    def _watch_shell_grab(self):
        """On Wayland an Xwayland grab "succeeds" even while GNOME Shell holds the keyboard (a menu
        is open, the overview), and it is dropped when the focus moves. Ask the Shell now and then,
        and grab again once it lets go."""
        from . import gshell
        if self._grab_watch or not gshell.active():
            return
        bridge, last = gshell.Bridge.get(), {"serial": None, "pending": False}

        def got(out, err):
            if err is not None or not out or self._seat is None or not self._newest():
                return
            busy, serial = out
            if busy or (last["serial"] is not None and serial != last["serial"]):
                last["pending"] = True
            last["serial"] = serial
            gw = self.get_window()
            if last["pending"] and not busy and gw is not None:
                last["pending"] = False
                # let go first and grab again a moment later, so Xwayland asks GNOME afresh
                self._seat.ungrab()
                Gdk.Display.get_default().flush()
                GLib.timeout_add(60, lambda: self._grab_again(gw))

        def poll():
            if self._closed:
                self._grab_watch = 0
                return False
            bridge.call_async("GrabState", done=got, timeout=1000)
            return True
        poll()
        self._grab_watch = GLib.timeout_add(150, poll)

    def _grab_again(self, gw):
        if not self._closed and self._seat is not None:
            self._seat.grab(gw, Gdk.SeatCapabilities.ALL, True, self._grab_cursor, None, None)
            gw.focus(Gdk.CURRENT_TIME)
        return False

    def set_cursor_name(self, name):
        gw = self.get_window()
        if gw is None:
            return
        cur = Gdk.Cursor.new_from_name(gw.get_display(), name) if name else \
            Gdk.Cursor.new_for_display(gw.get_display(), Gdk.CursorType.BLANK_CURSOR)
        gw.set_cursor(cur)
        if self._seat is not None:
            self._seat.ungrab()
            self._seat.grab(gw, Gdk.SeatCapabilities.ALL, True, cur, None, None)
            self._grab_cursor = cur

    def close(self):
        if self._closed:
            return
        self._closed = True
        if self._grab_watch:
            GLib.source_remove(self._grab_watch)
            self._grab_watch = 0
        if self in ScreenOverlay._open:
            ScreenOverlay._open.remove(self)
        if self._seat is not None:
            self._seat.ungrab()
            self._seat = None
        if self.frozen is not None:
            self.frozen.release()
        self.destroy()

    def _draw(self, _w, cr):
        self.paint(cr)
        return True

    # hooks
    def paint(self, cr):
        if self.shot_surface is not None:
            cr.set_source_surface(self.shot_surface, 0, 0)
            cr.paint()

    def on_motion(self, e):
        self.mx, self.my = e.x, e.y
        return True

    def on_press(self, e):
        return True

    def on_release(self, e):
        return True

    def on_scroll(self, e):
        return True

    def on_key(self, e):
        if e.keyval == Gdk.KEY_Escape:
            self.cancel()
        return True

    def on_key_release(self, e):
        return True

    def cancel(self):
        self.close()


def draw_pill(cr, text, cx, y, dark=True, font="Sans Bold 10", pad_x=12, pad_y=6, align="center", alpha=0.72):
    """A small glass-like label pill. Returns its rect."""
    layout = PangoCairo.create_layout(cr)
    layout.set_font_description(Pango.FontDescription.from_string(font))
    layout.set_markup(text, -1)
    tw, th = layout.get_pixel_size()
    w, h = tw + 2 * pad_x, th + 2 * pad_y
    x = cx - w / 2 if align == "center" else (cx if align == "left" else cx - w)
    glass.rounded_rect(cr, x, y, w, h, h / 2)
    cr.set_source_rgba(0.08, 0.09, 0.11, alpha) if dark else cr.set_source_rgba(1, 1, 1, 0.85)
    cr.fill_preserve()
    cr.set_source_rgba(1, 1, 1, 0.22 if dark else 0.6)
    cr.set_line_width(1)
    cr.stroke()
    cr.move_to(x + pad_x, y + pad_y)
    cr.set_source_rgba(1, 1, 1, 0.95) if dark else cr.set_source_rgba(0, 0, 0, 0.85)
    PangoCairo.show_layout(cr, layout)
    return x, y, w, h


class RegionSelector(ScreenOverlay):
    """Drag to select a region, or click to pick the window under the pointer.

    Hold Shift while dragging to move the selection instead of resizing it. Arrow keys nudge
    the selection; Enter confirms. `on_done(rect, pixbuf)` gets the chosen rect (x, y, w, h).
    """

    def __init__(self, app, on_done, on_cancel=None, hint="Drag to select text", allow_window=True,
                 confirm=False):
        super().__init__(app)
        self.on_done, self.on_cancel = on_done, on_cancel
        self.hint, self.allow_window, self.confirm = hint, allow_window, confirm
        self.start = None
        self.sel = None
        self.moving = False
        self.move_anchor = None
        self.hover_rect = None
        self.windows = []
        if allow_window:
            try:
                self.windows = [wm.visible_rect(w, app.x11) for w in wm.app_windows()]
            except Exception:
                self.windows = []
        self._update_hover()

    def _update_hover(self):
        self.hover_rect = None
        if not self.allow_window or self.start is not None:
            return
        for (x, y, w, h) in self.windows:
            if x <= self.mx < x + w and y <= self.my < y + h:
                self.hover_rect = (max(0, x), max(0, y), min(w, self.sw - max(0, x)), min(h, self.sh - max(0, y)))
                return

    def paint(self, cr):
        cr.set_source_surface(self.shot_surface, 0, 0)
        cr.paint()
        rect = self.sel or self.hover_rect
        accent = glass.THEME.accent if glass.THEME else (0.04, 0.52, 1)
        # dim everything except the selection (a cut-out rather than repainting the selection,
        # so it looks right while a Wayland frozen frame is still loading underneath)
        cr.save()
        cr.set_fill_rule(cairo.FILL_RULE_EVEN_ODD)
        cr.rectangle(0, 0, self.sw, self.sh)
        if rect:
            glass.rounded_rect(cr, *rect, 3)
        cr.set_source_rgba(0.02, 0.03, 0.06, 0.45)
        cr.fill()
        cr.restore()
        if rect:
            x, y, w, h = rect
            if self.sel is None:
                cr.save()
                glass.rounded_rect(cr, x, y, w, h, 3)
                cr.set_source_rgba(*accent, 0.10)
                cr.fill()
                cr.restore()
            glass.rounded_rect(cr, x - 1, y - 1, w + 2, h + 2, 4)
            cr.set_source_rgba(*accent, 1)
            cr.set_line_width(2)
            cr.stroke()
            if self.sel:
                for hx, hy in ((x, y), (x + w, y), (x, y + h), (x + w, y + h)):
                    cr.arc(hx, hy, 5, 0, 6.3)
                    cr.set_source_rgb(1, 1, 1)
                    cr.fill_preserve()
                    cr.set_source_rgba(*accent, 1)
                    cr.set_line_width(2)
                    cr.stroke()
                ly = y + h + 10 if y + h + 40 < self.sh else y - 34
                draw_pill(cr, f"{int(w)} × {int(h)}", x + w / 2, ly, font="Sans Bold 9.5")
        mon = capture.monitor_at(self.mx, self.my)
        hint = self.hint
        if self.allow_window and not self.sel:
            hint += "  ·  click a window"
        hint += "  ·  Shift to move  ·  Esc to cancel"
        draw_pill(cr, hint, mon["x"] + mon["width"] / 2, mon["y"] + 28, font="Sans 10.5", pad_x=18, pad_y=9)

    def on_motion(self, e):
        self.mx, self.my = e.x, e.y
        if self.start is not None:
            if e.state & Gdk.ModifierType.SHIFT_MASK and self.sel and self.move_anchor:
                # Shift held: slide the whole selection (and its anchor) with the pointer
                dx, dy = e.x - self.move_anchor[0], e.y - self.move_anchor[1]
                x, y, w, h = self.sel
                self.sel = (x + dx, y + dy, w, h)
                self.start = (self.start[0] + dx, self.start[1] + dy)
            else:
                sx, sy = self.start
                self.sel = (min(sx, e.x), min(sy, e.y), abs(e.x - sx), abs(e.y - sy))
            self.move_anchor = (e.x, e.y)
        else:
            self._update_hover()
        self.queue_draw()
        return True

    def on_press(self, e):
        if e.button == 3:
            self.cancel()
            return True
        if e.button == 1:
            self.start = (e.x, e.y)
            self.move_anchor = (e.x, e.y)
            self.sel = None
        return True

    def on_release(self, e):
        if e.button != 1 or self.start is None:
            return True
        if self.sel is None or self.sel[2] < 4 or self.sel[3] < 4:
            if self.hover_rect:
                self.sel = self.hover_rect
            else:
                self.start, self.sel = None, None
                self.queue_draw()
                return True
        if self.confirm:
            self.start = None
            self.queue_draw()
            return True
        self.finish()
        return True

    def on_key(self, e):
        k = e.keyval
        if k == Gdk.KEY_Escape:
            self.cancel()
        elif k in (Gdk.KEY_Return, Gdk.KEY_KP_Enter) and self.sel:
            self.finish()
        elif self.sel and k in (Gdk.KEY_Left, Gdk.KEY_Right, Gdk.KEY_Up, Gdk.KEY_Down):
            step = 10 if e.state & Gdk.ModifierType.SHIFT_MASK else 1
            dx = {Gdk.KEY_Left: -step, Gdk.KEY_Right: step}.get(k, 0)
            dy = {Gdk.KEY_Up: -step, Gdk.KEY_Down: step}.get(k, 0)
            x, y, w, h = self.sel
            self.sel = (x + dx, y + dy, w, h)
            self.queue_draw()
        return True

    def finish(self):
        x, y, w, h = (int(round(v)) for v in self.sel)
        x, y = max(0, x), max(0, y)
        w, h = min(w, self.sw - x), min(h, self.sh - y)
        if self.frozen is not None:
            crop = self.frozen.region(x, y, max(1, w), max(1, h))
        else:
            crop = self.shot.new_subpixbuf(x, y, max(1, w), max(1, h)).copy()
        self.close()
        GLib.idle_add(lambda: (self.on_done((x, y, w, h), crop), False)[1])

    def cancel(self):
        self.close()
        if self.on_cancel:
            self.on_cancel()
