"""ZoomIt: zoom and annotate the screen, live zoom, a break timer, snips and screen recording."""

import datetime
import math
import os
import shutil
import subprocess
import time

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
gi.require_version("PangoCairo", "1.0")
import cairo
from gi.repository import Gdk, GdkPixbuf, Gio, GLib, Gtk, Pango, PangoCairo

from .. import capture, glass, gshell, tray, util
from ..overlay import RegionSelector, ScreenOverlay, draw_pill
from .base import Action, Choice, Color, Group, Info, Module, Number, Path, Slider, Switch, Text

PEN_COLORS = {Gdk.KEY_r: ("Red", (1.0, 0.23, 0.19)), Gdk.KEY_g: ("Green", (0.2, 0.82, 0.35)),
              Gdk.KEY_b: ("Blue", (0.04, 0.52, 1.0)), Gdk.KEY_o: ("Orange", (1.0, 0.62, 0.04)),
              Gdk.KEY_y: ("Yellow", (1.0, 0.84, 0.04)), Gdk.KEY_p: ("Pink", (1.0, 0.18, 0.55))}
COLOR_BY_NAME = {v[0].lower(): v[1] for v in PEN_COLORS.values()}


class ZoomOverlay(ScreenOverlay):
    """Static zoom (pan with the mouse, scroll to change) that turns into a drawing surface."""

    def __init__(self, m, mode="zoom"):
        super().__init__(m.app, cursor="crosshair" if mode == "draw" else "zoom-in")
        self.m = m
        self.zoom = 1.0
        self.target = float(m.s("zoom_initial")) if mode == "zoom" else 1.0
        self.started_in = mode
        self.mode = mode
        self.view = (0.0, 0.0)          # top-left of the visible source rect, in screen px
        self.items = []                 # finished annotations
        self.current = None
        self.color = COLOR_BY_NAME.get(m.s("pen_color"), (1.0, 0.23, 0.19))
        self.width = float(m.s("pen_width"))
        self.highlighter = False
        self.board = None
        self.pixelate = False
        self.tab_down = False
        self.typing = None
        self.font_size = int(m.s("font_size"))
        self.toolbar = m.s("toolbar")
        self.anim = None
        self.exiting = False
        self.filter = cairo.FILTER_GOOD if m.s("zoom_smooth") else cairo.FILTER_NEAREST
        self._update_view()

    def open(self):
        super().open()
        if self.started_in == "zoom":
            self.animate_zoom(self.target)

    # ── view ──
    def _update_view(self):
        z = max(1.0, self.zoom)
        vw, vh = self.sw / z, self.sh / z
        # keep the pixel under the pointer fixed: the natural "magnify at the pointer" mapping
        vx = self.mx - self.mx / z
        vy = self.my - self.my / z
        self.view = (max(0.0, min(self.sw - vw, vx)), max(0.0, min(self.sh - vh, vy)))

    def animate_zoom(self, target, done=None):
        if self.anim:
            self.anim.cancel()
        start = self.zoom
        if not self.m.s("zoom_animate"):
            self.zoom = target
            self._update_view()
            self.queue_draw()
            if done:
                done()
            return

        def step(t):
            self.zoom = start + (target - start) * t
            self._update_view()
            self.queue_draw()
        self.anim = glass.animate(260, step, done, ease=glass.ease_out_cubic)

    def screen_to_source(self, x, y):
        z = max(1.0, self.zoom)
        return self.view[0] + x / z, self.view[1] + y / z

    # ── painting ──
    def paint(self, cr):
        self.paint_scene(cr)
        if self.mode == "zoom" and not self.exiting:
            mon = capture.monitor_at(self.mx, self.my)
            draw_pill(cr, f"{self.zoom:.1f}×  ·  scroll to zoom  ·  click to draw  ·  Esc to exit",
                      mon["x"] + mon["width"] / 2, mon["y"] + mon["height"] - 54, font="Sans 9.5", alpha=0.55)
        if self.mode in ("draw", "type") and self.toolbar:
            self._paint_toolbar(cr)

    def paint_scene(self, cr, export=False):
        z = max(1.0, self.zoom)
        if self.board:
            cr.set_source_rgb(*((1, 1, 1) if self.board == "white" else (0.07, 0.07, 0.08)))
            cr.paint()
        elif self.frozen is not None and not export:
            # GNOME Wayland: the compositor zooms the frozen frame shown beneath this window
            self.frozen.set_view(z, self.view[0], self.view[1], smooth=self.filter == cairo.FILTER_GOOD)
        else:
            if self.frozen is not None:
                self.frozen.ensure(self.view[0], self.view[1], self.sw / z + 1, self.sh / z + 1)
            cr.save()
            cr.scale(z, z)
            cr.translate(-self.view[0], -self.view[1])
            cr.set_source_surface(self.shot_surface, 0, 0)
            cr.get_source().set_filter(self.filter if z > 1.01 else cairo.FILTER_FAST)
            cr.paint()
            cr.restore()
        for it in self.items + ([self.current] if self.current else []):
            self._paint_item(cr, it)
        if self.typing:
            self._paint_item(cr, self.typing, caret=True)

    def _paint_item(self, cr, it, caret=False):
        kind = it["kind"]
        r, g, b = it["color"]
        a = 0.42 if it.get("hl") else 1.0
        cr.set_source_rgba(r, g, b, a)
        cr.set_line_width(it["width"])
        cr.set_line_cap(cairo.LINE_CAP_ROUND)
        cr.set_line_join(cairo.LINE_JOIN_ROUND)
        if kind == "pen":
            pts = it["points"]
            if len(pts) == 1:
                cr.arc(pts[0][0], pts[0][1], it["width"] / 2, 0, 6.3)
                cr.fill()
                return
            cr.move_to(*pts[0])
            for i in range(1, len(pts) - 1):        # smooth with midpoints
                mx, my = (pts[i][0] + pts[i + 1][0]) / 2, (pts[i][1] + pts[i + 1][1]) / 2
                cr.curve_to(pts[i][0], pts[i][1], pts[i][0], pts[i][1], mx, my)
            cr.line_to(*pts[-1])
            cr.stroke()
        elif kind in ("line", "arrow"):
            (x1, y1), (x2, y2) = it["a"], it["b"]
            cr.move_to(x1, y1)
            cr.line_to(x2, y2)
            cr.stroke()
            if kind == "arrow":
                ang = math.atan2(y2 - y1, x2 - x1)
                L = max(14, it["width"] * 4)
                for s in (-1, 1):
                    cr.move_to(x2, y2)
                    cr.line_to(x2 - L * math.cos(ang + s * 0.45), y2 - L * math.sin(ang + s * 0.45))
                cr.stroke()
        elif kind == "rect":
            (x1, y1), (x2, y2) = it["a"], it["b"]
            cr.rectangle(min(x1, x2), min(y1, y2), abs(x2 - x1), abs(y2 - y1))
            cr.stroke()
        elif kind == "ellipse":
            (x1, y1), (x2, y2) = it["a"], it["b"]
            cx, cy, rx, ry = (x1 + x2) / 2, (y1 + y2) / 2, abs(x2 - x1) / 2, abs(y2 - y1) / 2
            if rx > 0.5 and ry > 0.5:
                cr.save()
                cr.translate(cx, cy)
                cr.scale(rx, ry)
                cr.arc(0, 0, 1, 0, 2 * math.pi)
                cr.restore()
                cr.stroke()
        elif kind == "pixelate":
            (x1, y1), (x2, y2) = it["a"], it["b"]
            x, y, w, h = int(min(x1, x2)), int(min(y1, y2)), int(abs(x2 - x1)), int(abs(y2 - y1))
            if w > 2 and h > 2:
                if self.frozen is not None:
                    z = max(1.0, self.zoom)
                    self.frozen.ensure(self.view[0] + x / z, self.view[1] + y / z, w / z + 1, h / z + 1)
                block = 14
                small = cairo.ImageSurface(cairo.FORMAT_ARGB32, max(1, w // block), max(1, h // block))
                sc = cairo.Context(small)
                sc.scale(small.get_width() / w, small.get_height() / h)
                sc.translate(-x, -y)
                z = max(1.0, self.zoom)
                sc.scale(z, z)
                sc.translate(-self.view[0], -self.view[1])
                sc.set_source_surface(self.shot_surface, 0, 0)
                sc.paint()
                cr.save()
                cr.rectangle(x, y, w, h)
                cr.clip()
                cr.translate(x, y)
                cr.scale(w / small.get_width(), h / small.get_height())
                cr.set_source_surface(small, 0, 0)
                cr.get_source().set_filter(cairo.FILTER_NEAREST)
                cr.paint()
                cr.restore()
        elif kind == "text":
            layout = PangoCairo.create_layout(cr)
            layout.set_font_description(Pango.FontDescription.from_string(f"{self.m.s('font')} {it['size']}px"))
            layout.set_text(it["text"] + ("▏" if caret else ""), -1)
            cr.move_to(*it["a"])
            cr.set_source_rgba(r, g, b, 1)
            PangoCairo.show_layout(cr, layout)

    def _paint_toolbar(self, cr):
        mon = capture.monitor_at(self.mx, self.my)
        tool = ("Pixelate" if self.pixelate else "Highlighter" if self.highlighter else "Pen")
        name = next((n for n, c in PEN_COLORS.values() if c == self.color), "Custom")
        x0, y0, w0, h0 = draw_pill(cr, f"      {tool} · {name} · {self.width:.0f}px   "
                                       "<span alpha='60%'>R G B O Y P colour · Shift+colour highlighter · "
                                       "Shift line · Ctrl box · Tab ellipse · Ctrl+Shift arrow · X pixelate · "
                                       "T text · W/K board · E erase · Ctrl+Z undo · Ctrl+C copy · H hide</span>",
                                   mon["x"] + mon["width"] / 2, mon["y"] + 16, font="Sans 9.5", pad_x=14, pad_y=8,
                                   alpha=0.62)
        cr.arc(x0 + 18, y0 + h0 / 2, 6, 0, 6.3)
        cr.set_source_rgb(*self.color)
        cr.fill_preserve()
        cr.set_source_rgba(1, 1, 1, 0.7)
        cr.set_line_width(1)
        cr.stroke()

    # ── input ──
    def on_motion(self, e):
        self.mx, self.my = e.x, e.y
        if self.mode == "zoom" and not self.exiting:
            self._update_view()
            self.queue_draw()
        elif self.current is not None:
            shift = e.state & Gdk.ModifierType.SHIFT_MASK
            ctrl = e.state & Gdk.ModifierType.CONTROL_MASK
            kind = self._shape_kind(shift, ctrl)
            c = self.current
            if c["kind"] == "pen" and kind == "pen":
                c["points"].append((e.x, e.y))
            else:
                start = c["points"][0] if c["kind"] == "pen" else c["a"]
                c.clear()
                c.update(kind=kind, a=start, b=(e.x, e.y), color=self.color, width=self.width, hl=self.highlighter,
                         points=[start])
            self.queue_draw()
        elif self.mode in ("draw", "type") and self.toolbar:
            self.queue_draw()
        return True

    def _shape_kind(self, shift, ctrl):
        if self.pixelate:
            return "pixelate"
        if shift and ctrl:
            return "arrow"
        if ctrl:
            return "rect"
        if self.tab_down:
            return "ellipse"
        if shift:
            return "line"
        return "pen"

    def on_press(self, e):
        if e.button == 3:
            self.exit()
            return True
        if e.button != 1:
            return True
        if self.mode == "zoom":
            self.mode = "draw"
            self.set_cursor_name("crosshair")
            self.queue_draw()
            return True
        if self.mode == "type":
            self._finish_typing()
            self.typing = dict(kind="text", a=(e.x, e.y), text="", color=self.color, width=1, size=self.font_size)
            return True
        shift = e.state & Gdk.ModifierType.SHIFT_MASK
        ctrl = e.state & Gdk.ModifierType.CONTROL_MASK
        kind = self._shape_kind(shift, ctrl)
        self.current = dict(kind="pen" if kind == "pen" else kind, points=[(e.x, e.y)], a=(e.x, e.y), b=(e.x, e.y),
                            color=self.color, width=self.width * (3 if self.highlighter else 1), hl=self.highlighter)
        return True

    def on_release(self, e):
        if e.button == 1 and self.current is not None:
            self.items.append(self.current)
            self.current = None
            self.queue_draw()
        return True

    def on_scroll(self, e):
        d = 0
        if e.direction == Gdk.ScrollDirection.UP:
            d = 1
        elif e.direction == Gdk.ScrollDirection.DOWN:
            d = -1
        elif e.direction == Gdk.ScrollDirection.SMOOTH:
            d = -1 if e.delta_y > 0 else 1 if e.delta_y < 0 else 0
        ctrl = e.state & Gdk.ModifierType.CONTROL_MASK
        if self.mode == "zoom" and not ctrl:
            self.animate_zoom(max(1.0, min(8.0, self.target * (1.18 if d > 0 else 1 / 1.18))))
            self.target = max(1.0, min(8.0, self.target * (1.18 if d > 0 else 1 / 1.18)))
        elif self.mode == "type" or (self.typing is not None):
            self.font_size = max(8, min(200, self.font_size + d * 4))
            if self.typing:
                self.typing["size"] = self.font_size
        else:
            self.width = max(1.0, min(60.0, self.width + d))
        self.queue_draw()
        return True

    def on_key_release(self, e):
        if e.keyval == Gdk.KEY_Tab:
            self.tab_down = False
        return True

    def on_key(self, e):
        k = e.keyval
        ctrl = e.state & Gdk.ModifierType.CONTROL_MASK
        shift = e.state & Gdk.ModifierType.SHIFT_MASK
        if self.typing is not None:
            if k == Gdk.KEY_Escape:
                self._finish_typing()
                self.mode = "draw"
            elif k == Gdk.KEY_BackSpace:
                self.typing["text"] = self.typing["text"][:-1]
            elif k in (Gdk.KEY_Return, Gdk.KEY_KP_Enter):
                self.typing["text"] += "\n"
            else:
                ch = Gdk.keyval_to_unicode(k)
                if ch and not ctrl:
                    self.typing["text"] += chr(ch)
            self.queue_draw()
            return True
        if k == Gdk.KEY_Escape:
            if self.mode in ("draw", "type") and self.started_in == "zoom" and not self.items:
                self.mode = "zoom"
                self.set_cursor_name("zoom-in")
                self.queue_draw()
            else:
                self.exit()
            return True
        if k == Gdk.KEY_Tab:
            self.tab_down = True
            return True
        if self.mode == "zoom":
            if k in (Gdk.KEY_Up, Gdk.KEY_plus, Gdk.KEY_equal, Gdk.KEY_KP_Add):
                self.target = min(8.0, self.target * 1.18)
                self.animate_zoom(self.target)
            elif k in (Gdk.KEY_Down, Gdk.KEY_minus, Gdk.KEY_KP_Subtract):
                self.target = max(1.0, self.target / 1.18)
                self.animate_zoom(self.target)
            elif k == Gdk.KEY_space or k in PEN_COLORS:
                self.mode = "draw"
                self.set_cursor_name("crosshair")
                if k in PEN_COLORS:
                    self.color = PEN_COLORS[k][1]
            self.queue_draw()
            return True
        lower = Gdk.keyval_to_lower(k)
        if ctrl and lower == Gdk.KEY_z:
            if self.items:
                self.items.pop()
        elif ctrl and lower == Gdk.KEY_c:
            self.copy_image()
        elif ctrl and lower == Gdk.KEY_s:
            self.save_image()
        elif ctrl and k in (Gdk.KEY_Up, Gdk.KEY_Down):
            self.width = max(1.0, min(60.0, self.width + (1 if k == Gdk.KEY_Up else -1)))
        elif lower in PEN_COLORS and not ctrl:
            self.color = PEN_COLORS[lower][1]
            self.highlighter = bool(shift)
            self.pixelate = False
        elif lower == Gdk.KEY_e:
            self.items.clear()
        elif lower == Gdk.KEY_w:
            self.board = None if self.board == "white" else "white"
        elif lower == Gdk.KEY_k:
            self.board = None if self.board == "black" else "black"
        elif lower == Gdk.KEY_x:
            self.pixelate = not self.pixelate
        elif lower == Gdk.KEY_h:
            self.toolbar = not self.toolbar
        elif lower == Gdk.KEY_t:
            self.mode = "type"
            self.typing = dict(kind="text", a=(self.mx, self.my), text="", color=self.color, width=1, size=self.font_size)
            self.set_cursor_name("text")
        self.queue_draw()
        return True

    def _finish_typing(self):
        if self.typing and self.typing["text"].strip():
            self.items.append(self.typing)
        self.typing = None
        self.set_cursor_name("crosshair")

    def render(self):
        surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, self.sw, self.sh)
        cr = cairo.Context(surf)
        self.paint_scene(cr, export=True)
        return surf

    def copy_image(self):
        util.set_clipboard_image(glass.pixbuf_from_surface(self.render()))
        self.m.osd("Copied to the clipboard", "The zoomed, annotated view", icon="edit-copy-symbolic")

    def save_image(self):
        folder = os.path.expanduser(self.m.s("snip_folder") or "~/Pictures/Screenshots")
        os.makedirs(folder, exist_ok=True)
        path = os.path.join(folder, f"ZoomIt {datetime.datetime.now():%Y-%m-%d %H.%M.%S}.png")
        self.render().write_to_png(path)
        self.m.osd("Saved", path.replace(os.path.expanduser("~"), "~"), icon="document-save-symbolic")

    def exit(self):
        if self.exiting:
            return
        self.exiting = True
        if self.zoom > 1.01 and self.m.s("zoom_animate") and not self.items and not self.board:
            self.mode = "zoom"
            self.animate_zoom(1.0, self.close)
        else:
            self.close()

    def cancel(self):
        self.exit()


class BreakTimer(ScreenOverlay):
    def __init__(self, m):
        super().__init__(m.app, cursor="default", shot=False)
        self.m = m
        self.total = int(m.s("break_minutes")) * 60
        self.start = time.monotonic()
        self.rang = False
        bg = m.s("break_background")
        self.bg = None
        if bg == "faded":
            pb, k = capture.grab_scaled(0.25)
            self.bg = capture.blur(pb, radius=40, saturation=1.2, brightness=0.55, scale=0.2, src_scale=k)
        elif bg == "image" and m.s("break_image") and os.path.exists(os.path.expanduser(m.s("break_image"))):
            try:
                pb = GdkPixbuf.Pixbuf.new_from_file(os.path.expanduser(m.s("break_image")))
                if m.s("break_scale"):
                    k = max(self.sw / pb.get_width(), self.sh / pb.get_height())
                    pb = pb.scale_simple(int(pb.get_width() * k), int(pb.get_height() * k), GdkPixbuf.InterpType.BILINEAR)
                self.image = capture.pixbuf_to_surface(pb)
            except GLib.Error:
                self.image = None
        self.src = GLib.timeout_add(250, self._tick)

    def remaining(self):
        return self.total - (time.monotonic() - self.start)

    def _tick(self):
        if self._closed:
            return False
        if self.remaining() <= 0 and not self.rang:
            self.rang = True
            if self.m.s("break_sound"):
                path = os.path.expanduser(self.m.s("break_sound_file") or "")
                if path and os.path.exists(path):
                    util.play_file(path)
                else:
                    util.play_sound("alarm-clock-elapsed")
            if not self.m.s("break_show_elapsed"):
                self.close()
                return False
        self.queue_draw()
        return True

    def paint(self, cr):
        mon = capture.monitor_at_pointer()
        if self.bg is not None:
            self.bg.paint(cr, 0, 0)
        elif getattr(self, "image", None) is not None:
            cr.set_source_rgb(0, 0, 0)
            cr.paint()
            iw, ih = self.image.get_width(), self.image.get_height()
            cr.set_source_surface(self.image, (self.sw - iw) / 2, (self.sh - ih) / 2)
            cr.paint()
        else:
            cr.set_source_rgb(*glass.hex_rgb(self.m.s("break_color")))
            cr.paint()
        rem = self.remaining()
        over = rem < 0
        text = ("+" if over else "") + util.fmt_duration(abs(rem) if over else math.ceil(rem))
        op = self.m.s("break_opacity") / 100
        W, H = 560, 300
        pos = self.m.s("break_position")
        mx, my, mw, mh = mon["x"], mon["y"], mon["width"], mon["height"]
        px = {"left": mx + 60, "right": mx + mw - W - 60}.get(pos.split("-")[-1], mx + (mw - W) / 2)
        py = my + 60 if pos.startswith("top") else my + mh - H - 60 if pos.startswith("bottom") else my + (mh - H) / 2
        cr.push_group()
        glass.paint_glass(cr, px, py, W, H, 44, self.bg, (0, 0), "popup")
        # progress ring
        frac = 1.0 if over else max(0.0, rem / max(1, self.total))
        cx, cy = px + 110, py + H / 2
        cr.arc(cx, cy, 62, 0, 2 * math.pi)
        cr.set_source_rgba(1, 1, 1, 0.12)
        cr.set_line_width(10)
        cr.stroke()
        acc = (1.0, 0.27, 0.23) if over else glass.THEME.accent
        cr.arc(cx, cy, 62, -math.pi / 2, -math.pi / 2 + 2 * math.pi * frac)
        cr.set_source_rgb(*acc)
        cr.set_line_cap(cairo.LINE_CAP_ROUND)
        cr.stroke()
        pb = glass.symbolic_pixbuf("alarm-symbolic" if over else "preferences-system-time-symbolic", 40, (1, 1, 1, 0.9))
        if pb is not None:
            Gdk.cairo_set_source_pixbuf(cr, pb, cx - 20, cy - 20)
            cr.paint()
        layout = PangoCairo.create_layout(cr)
        layout.set_font_description(Pango.FontDescription.from_string("Sans Bold 74px"))
        layout.set_text(text, -1)
        tw, th = layout.get_pixel_size()
        cr.move_to(px + 210, cy - th / 2 - 14)
        cr.set_source_rgba(*((1, 0.45, 0.42) if over else (1, 1, 1)), 1)
        PangoCairo.show_layout(cr, layout)
        sub = PangoCairo.create_layout(cr)
        sub.set_font_description(Pango.FontDescription.from_string("Sans 15px"))
        sub.set_text("Break is over" if over else f"Back at {(datetime.datetime.now() + datetime.timedelta(seconds=rem)):%H:%M}", -1)
        cr.move_to(px + 214, cy + th / 2 - 8)
        cr.set_source_rgba(1, 1, 1, 0.65)
        PangoCairo.show_layout(cr, sub)
        cr.pop_group_to_source()
        cr.paint_with_alpha(op)
        draw_pill(cr, "↑ ↓ add or remove a minute  ·  Esc to end the break", mx + mw / 2, my + mh - 48,
                  font="Sans 9.5", alpha=0.45)

    def on_key(self, e):
        if e.keyval == Gdk.KEY_Escape:
            self.close()
        elif e.keyval in (Gdk.KEY_Up, Gdk.KEY_Right):
            self.total += 60
            self.rang = False
        elif e.keyval in (Gdk.KEY_Down, Gdk.KEY_Left):
            self.total = max(60, self.total - 60)
        self.queue_draw()
        return True

    def on_press(self, e):
        return True


class Recorder:
    def __init__(self, m):
        self.m = m
        self.proc = None
        self.out = None
        self.final = None
        self.started = 0
        self.icon = None

    @property
    def active(self):
        return self.proc is not None or self.shell_video is not None

    shell_video = None          # GNOME Wayland: file GNOME Shell's screencaster is writing
    audio_proc = None
    audio_file = None

    def start(self, rect=None):
        if gshell.active():
            return self._start_shell(rect)
        if not shutil.which("ffmpeg"):
            self.m.osd("FFmpeg isn't installed", "sudo apt install ffmpeg", icon="dialog-warning-symbolic", gradient="orange")
            return
        sw, sh = capture.screen_size()
        x, y, w, h = rect or (0, 0, sw, sh)
        w, h = w - w % 2, h - h % 2
        folder = os.path.expanduser(self.m.s("rec_folder") or "~/Videos")
        os.makedirs(folder, exist_ok=True)
        stamp = f"{datetime.datetime.now():%Y-%m-%d %H.%M.%S}"
        fmt = self.m.s("rec_format")
        self.final = os.path.join(folder, f"Recording {stamp}.{fmt}")
        self.out = self.final if fmt == "mp4" else os.path.join(GLib.get_tmp_dir(), f"glasstoys-rec-{stamp}.mp4")
        fps = int(self.m.s("rec_fps"))
        cmd = ["ffmpeg", "-y", "-loglevel", "error", "-f", "x11grab", "-draw_mouse", "1", "-framerate", str(fps),
               "-video_size", f"{w}x{h}", "-i", f"{os.environ.get('DISPLAY', ':0')}+{x},{y}"]
        audio = self.m.s("rec_audio") if fmt == "mp4" else "none"
        if audio != "none" and shutil.which("pactl"):
            dev = "default"
            if audio == "system":
                sink = subprocess.run(["pactl", "get-default-sink"], capture_output=True, text=True).stdout.strip()
                dev = f"{sink}.monitor" if sink else "default"
            cmd += ["-f", "pulse", "-i", dev]
        scale = float(self.m.s("rec_scale"))
        vf = [f"scale=trunc(iw*{scale}/2)*2:trunc(ih*{scale}/2)*2"] if scale < 0.999 else []
        cmd += (["-vf", ",".join(vf)] if vf else []) + ["-c:v", "libx264", "-preset", "veryfast", "-crf", "23",
                                                          "-pix_fmt", "yuv420p"]
        if audio != "none":
            cmd += ["-c:a", "aac", "-b:a", "160k"]
        cmd += [self.out]
        self.proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        self.started = time.monotonic()
        self.icon = tray.TrayIcon("glasstoys-recording", "Recording", self._paint_icon,
                                  lambda: [tray.MenuItem("Stop recording", self.stop)], on_activate=self.stop)
        self.icon.set_tooltip("Recording", "Click to stop")
        self.icon.start()
        self.m.osd("Recording", "Press the shortcut again or click the red dot to stop",
                   icon="media-record-symbolic", gradient="red")

    def _start_shell(self, rect):
        """Record with GNOME Shell's own screencaster (the only way on Wayland); FFmpeg then
        converts it to MP4 or GIF and mixes in sound recorded alongside."""
        bridge = gshell.Bridge.get()
        folder = os.path.expanduser(self.m.s("rec_folder") or "~/Videos")
        os.makedirs(folder, exist_ok=True)
        stamp = f"{datetime.datetime.now():%Y-%m-%d %H.%M.%S}"
        fmt = self.m.s("rec_format")
        self.final = os.path.join(folder, f"Recording {stamp}.{fmt}")
        x = y = w = h = 0
        if rect:
            x, y = bridge.to_stage(rect[0], rect[1])
            w, h = bridge.to_stage(rect[2], rect[3])
            w, h = w - w % 2, h - h % 2
        try:
            ok, filename = bridge.call("ScreencastStart", "(iiiisib)",
                                       (x, y, w, h, os.path.join(folder, f".glasstoys-recording-{stamp}"),
                                        int(self.m.s("rec_fps")), True), timeout=10000)
        except Exception as e:
            ok, filename = False, str(e)
        if not ok:
            self.m.osd("Recording failed", "GNOME couldn't start a screen recording", icon="dialog-warning-symbolic",
                       gradient="orange")
            return
        self.shell_video = filename
        audio = self.m.s("rec_audio") if fmt == "mp4" else "none"
        if audio != "none" and shutil.which("ffmpeg") and shutil.which("pactl"):
            dev = "default"
            if audio == "system":
                sink = subprocess.run(["pactl", "get-default-sink"], capture_output=True, text=True).stdout.strip()
                dev = f"{sink}.monitor" if sink else "default"
            self.audio_file = os.path.join(folder, f".glasstoys-recording-{stamp}.m4a")
            self.audio_proc = subprocess.Popen(["ffmpeg", "-y", "-loglevel", "error", "-f", "pulse", "-i", dev,
                                                "-c:a", "aac", "-b:a", "160k", self.audio_file],
                                               stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                                               stderr=subprocess.DEVNULL)
        self.started = time.monotonic()
        self.icon = tray.TrayIcon("glasstoys-recording", "Recording", self._paint_icon,
                                  lambda: [tray.MenuItem("Stop recording", self.stop)], on_activate=self.stop)
        self.icon.set_tooltip("Recording", "Click to stop")
        self.icon.start()
        self.m.osd("Recording", "Press the shortcut again or click the red dot to stop",
                   icon="media-record-symbolic", gradient="red")

    def _stop_shell(self):
        video, self.shell_video = self.shell_video, None
        if self.icon:
            self.icon.stop()
            self.icon = None
        try:
            gshell.Bridge.get().call("ScreencastStop", timeout=10000)
        except Exception as e:
            print("[glasstoys] stopping the screencast failed:", e, flush=True)
        audio = None
        if self.audio_proc is not None:
            try:
                self.audio_proc.communicate(b"q", timeout=5)
            except subprocess.TimeoutExpired:
                self.audio_proc.terminate()
            self.audio_proc = None
            audio, self.audio_file = self.audio_file, None
        dur = time.monotonic() - self.started
        fmt = os.path.splitext(self.final)[1].lstrip(".")
        if not shutil.which("ffmpeg"):
            # keep GNOME's own file (WebM or MP4) under the final name
            self.final = os.path.splitext(self.final)[0] + os.path.splitext(video)[1]
            GLib.timeout_add(500, lambda: (os.path.exists(video) and os.replace(video, self.final),
                                           self._saved(dur), False)[2])
            return
        scale = float(self.m.s("rec_scale"))
        if fmt == "gif":
            self.m.osd("Making the GIF…", icon="content-loading-symbolic", timeout=6000)
            vf = "fps=15,scale=iw*min(1\\,960/iw):-1:flags=lanczos"
            cmd = ["ffmpeg", "-y", "-loglevel", "error", "-i", video, "-vf",
                   f"{vf},split[a][b];[a]palettegen=stats_mode=diff[p];[b][p]paletteuse=dither=sierra2_4a", self.final]
        else:
            self.m.osd("Saving the recording…", icon="content-loading-symbolic", timeout=6000)
            cmd = ["ffmpeg", "-y", "-loglevel", "error", "-i", video]
            if audio and os.path.exists(audio):
                cmd += ["-i", audio, "-map", "0:v:0", "-map", "1:a:0", "-c:a", "aac", "-shortest"]
            if scale < 0.999:
                cmd += ["-vf", f"scale=trunc(iw*{scale}/2)*2:trunc(ih*{scale}/2)*2"]
            cmd += ["-c:v", "libx264", "-preset", "veryfast", "-crf", "23", "-pix_fmt", "yuv420p",
                    "-movflags", "+faststart", self.final]

        def convert():
            for _ in range(50):          # the screencaster finishes writing just after it stops
                if os.path.exists(video) and os.path.getsize(video) > 0:
                    break
                time.sleep(0.1)
            return subprocess.run(cmd, capture_output=True)

        def done(_r, _e):
            for f in (video, audio):
                if f and os.path.exists(f):
                    os.unlink(f)
            self._saved(dur)
        util.run_async(convert, done)

    @staticmethod
    def _paint_icon(cr):
        cr.arc(12, 12, 7, 0, 6.3)
        cr.set_source_rgb(1, 0.25, 0.22)
        cr.fill()
        cr.arc(12, 12, 9.5, 0, 6.3)
        cr.set_source_rgba(1, 1, 1, 0.9)
        cr.set_line_width(1.5)
        cr.stroke()

    def stop(self):
        if self.shell_video is not None:
            return self._stop_shell()
        if self.proc is None:
            return
        proc, self.proc = self.proc, None
        if self.icon:
            self.icon.stop()
            self.icon = None
        try:
            proc.communicate(b"q", timeout=8)
        except subprocess.TimeoutExpired:
            proc.terminate()
        dur = time.monotonic() - self.started
        if self.out != self.final:
            self.m.osd("Making the GIF…", icon="content-loading-symbolic", timeout=6000)
            scale = "fps=15,scale=iw*min(1\\,960/iw):-1:flags=lanczos"
            cmd = ["ffmpeg", "-y", "-loglevel", "error", "-i", self.out, "-vf",
                   f"{scale},split[a][b];[a]palettegen=stats_mode=diff[p];[b][p]paletteuse=dither=sierra2_4a", self.final]
            util.run_async(subprocess.run, lambda r, e: (os.path.exists(self.out) and os.unlink(self.out),
                                                         self._saved(dur)), cmd)
        else:
            self._saved(dur)

    def _saved(self, dur):
        if self.final and os.path.exists(self.final):
            self.m.osd(f"Saved a {util.fmt_duration(dur, short=True)} recording",
                       self.final.replace(os.path.expanduser("~"), "~"), icon="video-x-generic-symbolic")
            if self.m.s("rec_reveal"):
                util.reveal_path(self.final)
        else:
            self.m.osd("Recording failed", "FFmpeg couldn't capture the screen", icon="dialog-warning-symbolic",
                       gradient="orange")


class ZoomIt(Module):
    id = "zoomit"
    name = "ZoomIt"
    icon = "zoom-in-symbolic"
    gradient = "red"
    summary = "Zoom into the screen, draw on it, take a break timer, snip and record."
    description = ("Presentation tools: zoom in on any part of the screen and pan with the mouse, draw "
                   "arrows, boxes, highlights and text over it, blur private details, use a whiteboard, run "
                   "a live magnifier, show a break timer, and capture snips or recordings.")
    actions = [Action("zoom", "Zoom", "<Alt><Super>1", "Freeze and zoom the screen; click to draw"),
               Action("draw", "Draw on the screen", "<Alt><Super>2"),
               Action("break_timer", "Break timer", "<Alt><Super>3"),
               Action("live", "Live zoom", "<Alt><Super>4", "Toggle GNOME's magnifier"),
               Action("record", "Record the screen", "<Alt><Super>5", "Press again to stop"),
               Action("record_region", "Record a region", "", "Press the record shortcut to stop"),
               Action("snip", "Snip to the clipboard", "<Alt><Super>6"),
               Action("snip_save", "Snip to a file", "")]

    def __init__(self, app):
        super().__init__(app)
        self.overlay = None
        self.recorder = Recorder(self)
        self.mag = None
        self.a11y = None
        try:
            self.mag = Gio.Settings.new("org.gnome.desktop.a11y.magnifier")
            self.a11y = Gio.Settings.new("org.gnome.desktop.a11y.applications")
        except Exception:
            pass

    def schema(self):
        return [
            Group("Zoom", [
                Slider("zoom_initial", "Initial magnification", 2.0, min=1.25, max=4.0, step=0.25, digits=2, unit="×"),
                Switch("zoom_animate", "Animate zooming", True),
                Switch("zoom_smooth", "Smooth the zoomed image", True, "Off shows crisp pixels, useful for "
                       "pixel-level work."),
            ]),
            Group("Live zoom", [
                Slider("live_factor", "Magnification", 2.0, min=1.25, max=8.0, step=0.25, digits=2, unit="×"),
                Choice("live_tracking", "Follow the pointer", "proportional", options=[
                    ("proportional", "Proportionally"), ("centered", "Keep it centred"), ("push", "Push at the edges")]),
                Switch("live_lens", "Lens mode", False, "Magnify only a lens around the pointer."),
                Info("While live zoom is on, GNOME's Alt+Super+= and Alt+Super+− change the magnification."),
            ]),
            Group("Draw", [
                Choice("pen_color", "Starting colour", "red", options=[(c, c.title()) for c in COLOR_BY_NAME]),
                Number("pen_width", "Pen width", 5, min=1, max=60, unit="px"),
                Text("font", "Text font", "Sans Bold"),
                Number("font_size", "Text size", 36, min=8, max=200, unit="px"),
                Switch("toolbar", "Show the tool hints bar", True),
            ]),
            Group("Break timer", [
                Number("break_minutes", "Minutes", 10, min=1, max=180),
                Switch("break_show_elapsed", "Keep counting after it ends", True),
                Switch("break_sound", "Play a sound when it ends", False),
                Path("break_sound_file", "Sound file", "", "Leave empty for the system alarm.", when={"break_sound": True}),
                Switch("break_lock", "Lock the screen when the break starts", False),
                Slider("break_opacity", "Timer opacity", 100, min=10, max=100, step=5, unit="%"),
                Choice("break_position", "Timer position", "center", options=[
                    ("center", "Centre"), ("top-left", "Top left"), ("top", "Top"), ("top-right", "Top right"),
                    ("bottom-left", "Bottom left"), ("bottom", "Bottom"), ("bottom-right", "Bottom right")]),
                Choice("break_background", "Background", "faded", style="segmented",
                       options=[("faded", "Faded desktop"), ("solid", "Colour"), ("image", "Image")]),
                Color("break_color", "Background colour", "#1C1C1E", when={"break_background": "solid"}),
                Path("break_image", "Background image", "", when={"break_background": "image"}),
                Switch("break_scale", "Scale the image to the screen", True, when={"break_background": "image"}),
            ]),
            Group("Snip", [
                Path("snip_folder", "Save snips to", "~/Pictures/Screenshots", folder=True),
                Switch("snip_copy_too", "Also copy saved snips", True),
            ]),
            Group("Record", [
                Choice("rec_format", "Format", "mp4", style="segmented", options=[("mp4", "MP4"), ("gif", "GIF")]),
                Choice("rec_audio", "Audio", "none", options=[("none", "No audio"), ("system", "System sound"),
                                                              ("mic", "Microphone")], when={"rec_format": "mp4"}),
                Number("rec_fps", "Frame rate", 30, min=5, max=60, unit="fps"),
                Slider("rec_scale", "Scale", 1.0, min=0.25, max=1.0, step=0.05, digits=2, unit="×"),
                Path("rec_folder", "Save recordings to", "~/Videos", folder=True),
                Switch("rec_reveal", "Show the file when done", False),
            ]),
        ]

    def check(self):
        issues = []
        if not shutil.which("ffmpeg"):
            issues.append("FFmpeg isn't installed, so screen recording is unavailable.")
        if self.mag is None:
            issues.append("GNOME's magnifier settings weren't found, so live zoom is unavailable.")
        return issues

    def stop(self):
        if self.overlay is not None:
            self.overlay.close()
        self.recorder.stop()

    def status(self):
        if self.recorder.active:
            return f"Recording · {util.fmt_duration(time.monotonic() - self.recorder.started, short=True)}"
        if self.a11y is not None and self.a11y.get_boolean("screen-magnifier-enabled"):
            return "Live zoom on"
        return None

    def _open(self, mode):
        if self.overlay is not None and not self.overlay._closed:
            self.overlay.exit()
            return True
        self.overlay = ZoomOverlay(self, mode)
        self.overlay.open()
        return True

    def do_zoom(self, **_):
        return self._open("zoom")

    def do_draw(self, **_):
        return self._open("draw")

    def do_break_timer(self, **_):
        if self.s("break_lock"):
            subprocess.Popen(["gdbus", "call", "--session", "--dest", "org.gnome.ScreenSaver", "--object-path",
                              "/org/gnome/ScreenSaver", "--method", "org.gnome.ScreenSaver.Lock"],
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        BreakTimer(self).open()
        return True

    def do_live(self, **_):
        if self.a11y is None:
            raise RuntimeError("GNOME's magnifier isn't available")
        on = not self.a11y.get_boolean("screen-magnifier-enabled")
        if on:
            self.mag.set_double("mag-factor", float(self.s("live_factor")))
            self.mag.set_string("mouse-tracking", self.s("live_tracking"))
            self.mag.set_boolean("lens-mode", bool(self.s("live_lens")))
        self.a11y.set_boolean("screen-magnifier-enabled", on)
        self.osd("Live zoom on" if on else "Live zoom off",
                 f"{self.s('live_factor'):.2f}× · Alt+Super+= / − to change" if on else None, icon="zoom-in-symbolic")
        return on

    def do_snip(self, **_):
        RegionSelector(self.app, lambda r, pb: self._snipped(pb, save=False), hint="Select an area to copy").open()
        return True

    def do_snip_save(self, **_):
        RegionSelector(self.app, lambda r, pb: self._snipped(pb, save=True), hint="Select an area to save").open()
        return True

    def _snipped(self, pb, save):
        if save:
            folder = os.path.expanduser(self.s("snip_folder") or "~/Pictures/Screenshots")
            os.makedirs(folder, exist_ok=True)
            path = os.path.join(folder, f"Snip {datetime.datetime.now():%Y-%m-%d %H.%M.%S}.png")
            pb.savev(path, "png", [], [])
            if self.s("snip_copy_too"):
                util.set_clipboard_image(pb)
            self.osd("Snip saved", path.replace(os.path.expanduser("~"), "~"), icon="document-save-symbolic")
        else:
            util.set_clipboard_image(pb)
            self.osd("Snip copied", f"{pb.get_width()} × {pb.get_height()}", icon="edit-copy-symbolic")

    def do_record(self, **_):
        if self.recorder.active:
            self.recorder.stop()
        else:
            self.recorder.start()
        return self.recorder.active

    def do_record_region(self, **_):
        if self.recorder.active:
            self.recorder.stop()
            return False
        RegionSelector(self.app, lambda r, pb: self.recorder.start(r), hint="Select an area to record",
                       allow_window=True).open()
        return True

    def tray_items(self):
        return [tray.MenuItem("Zoom", self.do_zoom), tray.MenuItem("Draw", self.do_draw),
                tray.MenuItem("Break timer", self.do_break_timer),
                tray.MenuItem("Live zoom", self.do_live,
                              checked=bool(self.a11y and self.a11y.get_boolean("screen-magnifier-enabled"))),
                tray.MenuItem("Stop recording" if self.recorder.active else "Record the screen", self.do_record)]
