"""Mouse Utilities: Find My Mouse, Mouse Highlighter, Crosshairs (with gliding cursor), Mouse Jump,
CursorWrap and Auto-hide Cursor."""

import collections
import math
import time

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
import cairo
from gi.repository import Gdk, GLib, Gtk

from .. import capture, glass, wm
from ..overlay import draw_pill
from .base import Action, Choice, Color, Group, Info, Lines, Module, Number, Slider, Switch


def rgba(hexstr):
    h = hexstr.lstrip("#")
    r, g, b = (int(h[i:i + 2], 16) / 255 for i in (0, 2, 4))
    a = int(h[6:8], 16) / 255 if len(h) >= 8 else 1.0
    return r, g, b, a


def screen_rect():
    sw, sh = capture.screen_size()
    return 0, 0, sw, sh


class FullOverlay(glass.Overlay):
    """Click-through overlay covering the whole X screen, painted by a callback."""

    def __init__(self, painter):
        super().__init__(click_through=True, override=True)
        self.painter = painter
        x, y, w, h = screen_rect()
        self.move(x, y)
        self.set_default_size(w, h)
        self.resize(w, h)
        self.connect("draw", self._draw)

    def _draw(self, _w, cr):
        self.clear(cr)
        self.painter(cr)
        return True


class FindMyMouse:
    def __init__(self, m):
        self.m = m
        self.win = None
        self.anim_t = 0.0
        self.anim = None
        self.started = 0
        self.last_move = 0
        self.last_pos = None
        self.closing = False
        self.alpha_k = 1.0
        self.ctrl_taps = []
        self.trail = collections.deque()
        self.cooldown = 0

    def show(self):
        if self.win is not None:
            return
        if self._excluded():
            return
        self.win = FullOverlay(self._paint)
        self.win.show_all()
        self.started = self.last_move = time.monotonic()
        self.last_pos = self.m.app.x11.pointer()[:2]
        self.closing = False
        self.alpha_k = 1.0
        self.m.need_buttons(self, True)
        self.m.need_keys(self, True)
        self.m._ensure_tick()

        def step(t):
            self.anim_t = t
        self.anim = glass.animate(int(self.m.s("fmm_duration")), step, ease=glass.ease_out_cubic)

    def _excluded(self):
        names = [e.strip().lower() for e in self.m.s("fmm_excluded") or [] if e.strip()]
        if not names:
            return False
        w = wm.active_window()
        if w is None:
            return False
        hay = f"{w.get_name()} {w.get_class_group_name()} {w.get_class_instance_name()}".lower()
        return any(n in hay for n in names)

    def hide(self):
        if self.win is None or self.closing:
            return
        self.closing = True

        def step(t):
            self.alpha_k = 1 - t
            if self.win is not None:
                self.win.queue_draw()

        def done():
            if self.win is not None:
                self.win.destroy()
            self.win = None
            self.closing = False
            self.cooldown = time.monotonic() + 0.4
            self.m.need_buttons(self, False)
            self.m.need_keys(self, self.m.s("fmm_enabled") and self.m.s("fmm_activation").startswith("double"))
        glass.animate(220, step, done)

    def tick(self, x, y):
        if self.win is not None:
            if (x, y) != self.last_pos:
                self.last_move = time.monotonic()
                self.last_pos = (x, y)
            self.win.queue_draw()
            idle = time.monotonic() - self.last_move
            if not self.closing and time.monotonic() - self.started > self.m.s("fmm_duration") / 1000 + 0.3 and \
                    idle > 1.2:
                self.hide()
            return
        if self.m.s("fmm_activation") == "shake" and time.monotonic() > self.cooldown:
            self._shake(x, y)

    def _shake(self, x, y):
        now = time.monotonic()
        tr = self.trail
        tr.append((now, x, y))
        window = self.m.s("fmm_shake_interval") / 1000
        while tr and now - tr[0][0] > window:
            tr.popleft()
        if len(tr) < 6:
            return
        dist = sum(math.hypot(b[1] - a[1], b[2] - a[2]) for a, b in zip(tr, list(tr)[1:]))
        xs, ys = [p[1] for p in tr], [p[2] for p in tr]
        diag = max(1.0, math.hypot(max(xs) - min(xs), max(ys) - min(ys)))
        if dist >= self.m.s("fmm_shake_distance") and dist / diag >= self.m.s("fmm_shake_factor") / 100:
            tr.clear()
            self.show()

    def on_key(self, code, pressed):
        if self.win is not None:
            if pressed:
                self.hide()
            return
        act = self.m.s("fmm_activation")
        if not act.startswith("double"):
            return
        x11 = self.m.app.x11
        want = x11.keycode("Control_L" if act == "double_left_ctrl" else "Control_R")
        if code != want:
            if pressed:
                self.ctrl_taps.clear()      # any other key breaks the sequence (e.g. Ctrl+C)
            return
        if pressed:
            return
        if self.m.s("fmm_require_super"):
            down = x11.keys_down()
            if not any(x11.keycode(k) in down for k in ("Super_L", "Super_R")):
                return
        now = time.monotonic()
        self.ctrl_taps = [t for t in self.ctrl_taps if now - t < 0.45] + [now]
        if len(self.ctrl_taps) >= 2 and now > self.cooldown:
            self.ctrl_taps.clear()
            GLib.idle_add(lambda: (self.show(), False)[1])

    def on_button(self, _code, pressed):
        if pressed and self.win is not None:
            self.hide()

    def _paint(self, cr):
        x, y = self.last_pos or self.m.app.x11.pointer()[:2]
        t = self.anim_t
        radius = self.m.s("fmm_radius")
        zoom = self.m.s("fmm_zoom")
        r = radius * (zoom - (zoom - 1) * t)
        br, bg, bb, ba = rgba(self.m.s("fmm_background"))
        sr, sg, sb, sa = rgba(self.m.s("fmm_spotlight"))
        a = ba * min(1.0, t * 1.6) * self.alpha_k
        cr.set_fill_rule(cairo.FILL_RULE_EVEN_ODD)
        sw, sh = capture.screen_size()
        cr.rectangle(0, 0, sw, sh)
        cr.arc(x, y, r, 0, 2 * math.pi)
        cr.set_source_rgba(br, bg, bb, a)
        cr.fill()
        # glassy rim: soft glow plus a bright edge
        g = cairo.RadialGradient(x, y, r * 0.82, x, y, r * 1.08)
        g.add_color_stop_rgba(0, sr, sg, sb, 0)
        g.add_color_stop_rgba(0.75, sr, sg, sb, 0.22 * sa * self.alpha_k)
        g.add_color_stop_rgba(1, sr, sg, sb, 0)
        cr.set_source(g)
        cr.arc(x, y, r * 1.08, 0, 2 * math.pi)
        cr.fill()
        cr.arc(x, y, r, 0, 2 * math.pi)
        cr.set_source_rgba(sr, sg, sb, 0.85 * sa * self.alpha_k)
        cr.set_line_width(2)
        cr.stroke()


class Highlighter:
    def __init__(self, m):
        self.m = m
        self.win = None
        self.effects = []          # dicts: x, y, color, start, held, released_at, button
        self.pos = (0, 0)
        self.held = {}

    @property
    def active(self):
        return self.win is not None

    def toggle(self):
        if self.win is None:
            self.win = FullOverlay(self._paint)
            self.win.show_all()
            self.m.need_buttons(self, True)
            self.m.osd("Mouse Highlighter on", "Clicks are now highlighted", icon="input-mouse-symbolic")
        else:
            self.win.destroy()
            self.win = None
            self.effects.clear()
            self.held.clear()
            self.m.need_buttons(self, False)
            self.m.osd("Mouse Highlighter off", icon="input-mouse-symbolic", gradient="graphite")

    def on_button(self, code, pressed):
        if self.win is None or code not in (1, 3):
            return
        x, y = self.m.app.x11.pointer()[:2]
        if pressed:
            color = self.m.s("hl_primary") if code == 1 else self.m.s("hl_secondary")
            e = dict(x=x, y=y, color=rgba(color), start=time.monotonic(), held=True, released=None, button=code)
            self.effects.append(e)
            self.held[code] = e
        else:
            e = self.held.pop(code, None)
            if e is not None:
                e["held"] = False
                e["released"] = time.monotonic()

    def tick(self, x, y):
        if self.win is None:
            return
        moved = (x, y) != self.pos
        self.pos = (x, y)
        now = time.monotonic()
        mode = self.m.s("hl_mode")
        keep = []
        for e in self.effects:
            if e["held"] and (self.m.s("hl_follow") or mode != "ripple"):
                e["x"], e["y"] = x, y
            if mode == "ripple":
                if now - e["start"] < self.m.s("hl_ripple_duration") / 1000 or e["held"]:
                    keep.append(e)
            else:
                if e["held"] or now - e["released"] < (self.m.s("hl_fade_delay") + self.m.s("hl_fade_duration")) / 1000:
                    keep.append(e)
        self.effects = keep
        if self.effects or moved or rgba(self.m.s("hl_always"))[3] > 0:
            self.win.queue_draw()

    def _paint(self, cr):
        mode = self.m.s("hl_mode")
        now = time.monotonic()
        ar, ag, ab, aa = rgba(self.m.s("hl_always"))
        radius = self.m.s("hl_radius")
        x0, y0 = self.pos
        if mode == "spotlight" and any(e["held"] or e["released"] for e in self.effects):
            e = self.effects[-1]
            k = self._fade(e, now)
            r, g, b, a = e["color"]
            sw, sh = capture.screen_size()
            cr.set_fill_rule(cairo.FILL_RULE_EVEN_ODD)
            cr.rectangle(0, 0, sw, sh)
            cr.arc(e["x"], e["y"], radius * 2.2, 0, 2 * math.pi)
            cr.set_source_rgba(0, 0, 0, 0.55 * k)
            cr.fill()
            cr.set_fill_rule(cairo.FILL_RULE_WINDING)
            cr.arc(e["x"], e["y"], radius * 2.2, 0, 2 * math.pi)
            cr.set_source_rgba(r, g, b, a * 0.9 * k)
            cr.set_line_width(3)
            cr.stroke()
        elif aa > 0:
            cr.arc(x0, y0, radius, 0, 2 * math.pi)
            cr.set_source_rgba(ar, ag, ab, aa)
            cr.fill()
        for e in self.effects:
            r, g, b, a = e["color"]
            if mode == "ripple":
                dur = self.m.s("hl_ripple_duration") / 1000
                t = min(1.0, (now - e["start"]) / dur) if not e["held"] else min(1.0, (now - e["start"]) / dur)
                size = self.m.s("hl_ripple_size")
                inten = self.m.s("hl_ripple_intensity")
                for k in range(3):
                    tt = max(0.0, t - k * 0.18)
                    if tt <= 0:
                        continue
                    rad = size * (0.2 + 0.8 * glass.ease_out_cubic(tt))
                    cr.arc(e["x"], e["y"], rad, 0, 2 * math.pi)
                    cr.set_source_rgba(r, g, b, max(0.0, a * inten * (1 - tt)))
                    cr.set_line_width(3.5 - k)
                    cr.stroke()
                if e["held"]:
                    cr.arc(e["x"], e["y"], size * 0.22, 0, 2 * math.pi)
                    cr.set_source_rgba(r, g, b, a * 0.6)
                    cr.fill()
            elif mode == "circle":
                k = self._fade(e, now)
                cr.arc(e["x"], e["y"], radius, 0, 2 * math.pi)
                cr.set_source_rgba(r, g, b, a * k)
                cr.fill()

    def _fade(self, e, now):
        if e["held"]:
            return 1.0
        since = (now - e["released"]) * 1000 - self.m.s("hl_fade_delay")
        if since <= 0:
            return 1.0
        return max(0.0, 1 - since / max(1, self.m.s("hl_fade_duration")))


class Crosshairs:
    """Four thin click-through windows (the arms) that follow the pointer."""

    def __init__(self, m):
        self.m = m
        self.arms = []
        self.pos = None
        self.glide = None       # None | ("x", value, dir) | ("y", x, value, dir)
        self.glide_src = 0

    @property
    def active(self):
        return bool(self.arms)

    def toggle(self, quiet=False):
        if self.arms:
            for a in self.arms:
                a.destroy()
            self.arms = []
            if not quiet:
                self.m.osd("Crosshairs off", icon="find-location-symbolic", gradient="graphite")
        else:
            for _ in range(4):
                a = glass.Overlay(click_through=True, override=True)
                a.connect("draw", self._draw_arm)
                self.arms.append(a)
            self.pos = None
            self.tick(*self.m.app.x11.pointer()[:2])
            if not quiet:
                self.m.osd("Crosshairs on", icon="find-location-symbolic")

    def _draw_arm(self, w, cr):
        glass.Overlay.clear(cr)
        a = w.get_allocation()
        r, g, b, _ = rgba(self.m.s("ch_color"))
        op = self.m.s("ch_opacity") / 100
        br, bg, bb, _ = rgba(self.m.s("ch_border_color"))
        bs = self.m.s("ch_border_size")
        if bs:
            cr.rectangle(0, 0, a.width, a.height)
            cr.set_source_rgba(br, bg, bb, op)
            cr.fill()
        cr.rectangle(bs, bs, max(0, a.width - 2 * bs), max(0, a.height - 2 * bs))
        cr.set_source_rgba(r, g, b, op)
        cr.fill()
        return True

    def tick(self, x, y):
        if not self.arms:
            return
        if self.glide is not None:
            x, y = self._glide_pos(x, y)
        if (x, y) == self.pos:
            return
        self.pos = (x, y)
        sw, sh = capture.screen_size()
        t = int(self.m.s("ch_thickness")) + 2 * int(self.m.s("ch_border_size"))
        gap = int(self.m.s("ch_radius"))
        fixed = int(self.m.s("ch_fixed_length")) if self.m.s("ch_fix_length") else 0
        orient = self.m.s("ch_orientation")
        half = t // 2
        left = (x - gap - (fixed or x), y - half, fixed or max(0, x - gap), t)
        right = (x + gap, y - half, fixed or max(0, sw - x - gap), t)
        top = (x - half, y - gap - (fixed or y), t, fixed or max(0, y - gap))
        bottom = (x - half, y + gap, t, fixed or max(0, sh - y - gap))
        rects = [left, right, top, bottom]
        show = [orient in ("both", "horizontal")] * 2 + [orient in ("both", "vertical")] * 2
        if self.glide is not None:
            show = [False, False, True, True] if self.glide[0] == "x" else [True, True, False, False]
            if self.glide[0] == "x":
                rects[2] = (x - half, 0, t, sh)
                rects[3] = (x - half, sh, t, 1)
            else:
                rects[0] = (0, y - half, sw, t)
                rects[1] = (sw, y - half, 1, t)
        for arm, (rx, ry, rw, rh), vis in zip(self.arms, rects, show):
            if not vis or rw <= 0 or rh <= 0:
                arm.hide()
                continue
            arm.move(int(rx), int(ry))
            arm.resize(max(1, int(rw)), max(1, int(rh)))
            if not arm.get_visible():
                arm.show_all()
            arm.queue_draw()

    # gliding cursor: press the shortcut to start a vertical sweep, again to lock X and sweep
    # down, and a third time to click at the crossing point.
    def glide_step(self):
        sw, sh = capture.screen_size()
        if self.glide is None:
            if not self.arms:
                self.toggle(quiet=True)
                self._glide_owned = True
            else:
                self._glide_owned = False
            self.glide = ["x", 0.0, 1, time.monotonic()]
            self.m.osd("Gliding cursor", "Press the shortcut again to stop the line", icon="find-location-symbolic",
                       timeout=1200)
            self.glide_src = GLib.timeout_add(16, self._glide_tick)
        elif self.glide[0] == "x":
            self.glide = ["y", self.glide[1], 0.0, 1, time.monotonic()]
        else:
            x, y = int(self.glide[1]), int(self.glide[2])
            self.glide_stop()
            self.m.app.x11.warp(x, y)
            GLib.timeout_add(60, lambda: (self.m.app.x11.click(1), False)[1])

    def glide_stop(self):
        if self.glide_src:
            GLib.source_remove(self.glide_src)
            self.glide_src = 0
        self.glide = None
        if getattr(self, "_glide_owned", False) and self.arms:
            self.toggle(quiet=True)
        self.pos = None

    def _glide_tick(self):
        if self.glide is None:
            return False
        sw, sh = capture.screen_size()
        speed = self.m.s("ch_glide_speed")
        if self.glide[0] == "x":
            g = self.glide
            g[1] += g[2] * speed * 0.016 * 60
            if g[1] >= sw - 1 or g[1] <= 0:
                g[2] = -g[2]
                g[1] = max(0, min(sw - 1, g[1]))
        else:
            g = self.glide
            g[2] += g[3] * speed * 0.016 * 60
            if g[2] >= sh - 1 or g[2] <= 0:
                g[3] = -g[3]
                g[2] = max(0, min(sh - 1, g[2]))
        self.pos = None
        self.tick(0, 0)
        return True

    def _glide_pos(self, x, y):
        g = self.glide
        return (int(g[1]), 0) if g[0] == "x" else (int(g[1]), int(g[2]))


class JumpWindow(glass.GlassWindow):
    def __init__(self, m):
        super().__init__(kind="popup", radius=24, shadow=30, header=False, popup_type=False)
        self.m = m
        self.set_keep_above(True)
        self.set_skip_taskbar_hint(True)
        self.set_type_hint(Gdk.WindowTypeHint.DIALOG)
        self.mons = capture.monitors()
        sw, sh = capture.screen_size()
        maxw, maxh = self.m.s("mj_width"), self.m.s("mj_height")
        cur = capture.monitor_at_pointer()
        maxw = min(maxw, int(cur["width"] * 0.7))
        maxh = min(maxh, int(cur["height"] * 0.7))
        minx = min(mm["x"] for mm in self.mons)
        miny = min(mm["y"] for mm in self.mons)
        maxx = max(mm["x"] + mm["width"] for mm in self.mons)
        maxy = max(mm["y"] + mm["height"] for mm in self.mons)
        self.bounds = (minx, miny, maxx - minx, maxy - miny)
        self.bezel = 10 if self.m.s("mj_style") == "bezelled" else 0
        self.k = min((maxw - 2 * self.bezel) / self.bounds[2], (maxh - 2 * self.bezel) / self.bounds[3])
        # a thumbnail only needs a small capture (much cheaper on Wayland)
        pb, self.shot_k = capture.grab_scaled(min(1.0, self.k * 2))
        self.shot = capture.pixbuf_to_surface(pb)
        self.pad = 14
        w = int(self.bounds[2] * self.k) + 2 * self.pad + 2 * self.bezel
        h = int(self.bounds[3] * self.k) + 2 * self.pad + 2 * self.bezel
        self.hover = None
        da = Gtk.DrawingArea()
        da.set_size_request(w, h)
        da.add_events(Gdk.EventMask.POINTER_MOTION_MASK | Gdk.EventMask.BUTTON_PRESS_MASK |
                      Gdk.EventMask.LEAVE_NOTIFY_MASK)
        da.connect("draw", self._draw)
        da.connect("motion-notify-event", self._motion)
        da.connect("button-press-event", self._click)
        da.connect("leave-notify-event", lambda *_: (setattr(self, "hover", None), da.queue_draw()))
        self.da = da
        self.add(da)
        self.set_glass_size(w, h)
        px, py = capture.pointer_position()
        x = min(max(cur["x"] + 10, px - w // 2), cur["x"] + cur["width"] - w - 10)
        y = min(max(cur["y"] + 10, py - h // 2), cur["y"] + cur["height"] - h - 10)
        self.capture_backdrop_around(x, y, w, h)
        self.move_glass(x, y)
        self.connect("key-press-event", self._key)
        self.connect("focus-out-event", lambda *_: GLib.timeout_add(80, lambda: (not self.is_active() and
                                                                                  self.close_jump(), False)[1]))

    def _to_screen(self, ex, ey):
        bx, by, bw, bh = self.bounds
        o = self.pad + self.bezel
        return bx + (ex - o) / self.k, by + (ey - o) / self.k

    def _draw(self, _w, cr):
        bx, by, bw, bh = self.bounds
        o = self.pad + self.bezel
        acc = glass.THEME.accent
        for mm in self.mons:
            x = o + (mm["x"] - bx) * self.k
            y = o + (mm["y"] - by) * self.k
            w, h = mm["width"] * self.k, mm["height"] * self.k
            if self.bezel:
                glass.rounded_rect(cr, x - self.bezel, y - self.bezel, w + 2 * self.bezel, h + 2 * self.bezel, 12)
                cr.set_source_rgba(0.05, 0.05, 0.07, 0.95)
                cr.fill()
            cr.save()
            glass.rounded_rect(cr, x, y, w, h, 6 if self.bezel else 10)
            cr.clip()
            cr.translate(x, y)
            cr.scale(self.k / self.shot_k, self.k / self.shot_k)
            cr.set_source_surface(self.shot, -mm["x"] * self.shot_k, -mm["y"] * self.shot_k)
            cr.get_source().set_filter(cairo.FILTER_GOOD)
            cr.paint()
            cr.restore()
            if len(self.mons) > 1:
                draw_pill(cr, str(mm["number"]), x + 22, y + 10, font="Sans Bold 10", pad_x=8, pad_y=3)
        px, py = capture.pointer_position()
        cx, cy = o + (px - bx) * self.k, o + (py - by) * self.k
        cr.arc(cx, cy, 4, 0, 6.3)
        cr.set_source_rgba(1, 1, 1, 0.9)
        cr.fill()
        if self.hover is not None:
            hx, hy = self.hover
            cr.set_source_rgba(*acc, 0.9)
            cr.set_line_width(1.5)
            cr.move_to(hx, o)
            cr.line_to(hx, o + bh * self.k)
            cr.move_to(o, hy)
            cr.line_to(o + bw * self.k, hy)
            cr.stroke()
            cr.arc(hx, hy, 7, 0, 6.3)
            cr.set_source_rgba(*acc, 0.35)
            cr.fill_preserve()
            cr.set_source_rgba(1, 1, 1, 0.95)
            cr.stroke()

    def _motion(self, _w, e):
        self.hover = (e.x, e.y)
        self.da.queue_draw()

    def _click(self, _w, e):
        if e.button == 3:
            self.close_jump()
            return True
        sx, sy = self._to_screen(e.x, e.y)
        self.jump(sx, sy)
        return True

    def jump(self, sx, sy):
        bx, by, bw, bh = self.bounds
        sx = max(bx, min(bx + bw - 1, sx))
        sy = max(by, min(by + bh - 1, sy))
        self.close_jump(lambda: self.m.app.x11.warp(int(sx), int(sy)))

    def _key(self, _w, e):
        k = e.keyval
        if k == Gdk.KEY_Escape:
            self.close_jump()
            return True
        idx = None
        if Gdk.KEY_1 <= k <= Gdk.KEY_9:
            idx = k - Gdk.KEY_1
        elif Gdk.KEY_KP_1 <= k <= Gdk.KEY_KP_9:
            idx = k - Gdk.KEY_KP_1
        elif k in (Gdk.KEY_Home,):
            idx = 0
        elif k in (Gdk.KEY_End,):
            idx = len(self.mons) - 1
        elif k in (Gdk.KEY_p, Gdk.KEY_P):
            idx = next((i for i, mm in enumerate(self.mons) if mm["primary"]), 0)
        elif k in (Gdk.KEY_Left, Gdk.KEY_Right):
            cur = capture.monitor_at_pointer()["number"] - 1
            idx = (cur + (1 if k == Gdk.KEY_Right else -1)) % len(self.mons)
        elif k in (Gdk.KEY_Return, Gdk.KEY_KP_Enter) and self.hover:
            self.jump(*self._to_screen(*self.hover))
            return True
        if idx is not None and idx < len(self.mons):
            mm = self.mons[idx]
            self.jump(mm["x"] + mm["width"] / 2, mm["y"] + mm["height"] / 2)
        return True

    def open(self):
        self.fade_in(dy=0, duration=180)
        glass.present_focused(self, self.m.app.startup_id)

    def close_jump(self, then=None):
        if getattr(self, "_closing", False):
            return
        self._closing = True
        self.fade_out(lambda: (self.destroy(), then and then()), duration=100)


class MouseUtilities(Module):
    id = "mouse"
    name = "Mouse Utilities"
    icon = "input-mouse-symbolic"
    gradient = "green"
    summary = "Find, highlight, aim and teleport your pointer."
    description = ("Find My Mouse spotlights the pointer when you double-tap Ctrl or shake the mouse. "
                   "The Highlighter shows your clicks for presentations and recordings, Crosshairs mark the "
                   "pointer across the screen, Mouse Jump teleports across big or multiple displays, and "
                   "CursorWrap and Auto-hide Cursor round it out.")
    actions = [Action("find", "Find my mouse", "", "Also triggered by double-tapping Ctrl or shaking the mouse"),
               Action("highlighter", "Toggle Mouse Highlighter", "<Shift><Super>h"),
               Action("crosshairs", "Toggle Crosshairs", "<Alt><Super>p"),
               Action("jump", "Mouse Jump", "<Shift><Super>d"),
               Action("glide", "Gliding cursor", "<Alt><Super>period", "Press repeatedly: sweep across, sweep "
                      "down, click", launcher=False)]

    def __init__(self, app):
        super().__init__(app)
        self.fmm = FindMyMouse(self)
        self.hl = Highlighter(self)
        self.ch = Crosshairs(self)
        self.tick_src = 0
        self.wants = {"keys": set(), "buttons": set()}
        self.last_input = time.monotonic()
        self.last_pos = None
        self.jumpwin = None

    def schema(self):
        return [
            Group("Find My Mouse", [
                Switch("fmm_enabled", "Enable Find My Mouse", True),
                Choice("fmm_activation", "Activate by", "double_left_ctrl", options=[
                    ("double_left_ctrl", "Pressing Left Ctrl twice"), ("double_right_ctrl", "Pressing Right Ctrl twice"),
                    ("shake", "Shaking the mouse"), ("shortcut", "Only the shortcut")], when={"fmm_enabled": True}),
                Switch("fmm_require_super", "Only while holding the Super key", False,
                       when={"fmm_enabled": True, "fmm_activation": ("double_left_ctrl", "double_right_ctrl")}),
                Number("fmm_shake_interval", "Shake detection window", 1000, min=300, max=3000, step=100, unit="ms",
                       when={"fmm_enabled": True, "fmm_activation": "shake"}),
                Number("fmm_shake_distance", "Minimum shake distance", 1000, min=200, max=5000, step=100, unit="px",
                       when={"fmm_enabled": True, "fmm_activation": "shake"}),
                Slider("fmm_shake_factor", "Shake sensitivity", 400, "How much back-and-forth is needed. Lower "
                       "is more sensitive.", min=200, max=1000, step=50, unit="%",
                       when={"fmm_enabled": True, "fmm_activation": "shake"}),
                Color("fmm_background", "Backdrop", "#000000B3", alpha=True, when={"fmm_enabled": True}),
                Color("fmm_spotlight", "Spotlight rim", "#FFFFFFFF", alpha=True, when={"fmm_enabled": True}),
                Number("fmm_radius", "Spotlight radius", 100, min=40, max=400, step=10, unit="px", when={"fmm_enabled": True}),
                Number("fmm_zoom", "Initial zoom", 9, min=1, max=20, unit="×", when={"fmm_enabled": True}),
                Number("fmm_duration", "Animation", 500, min=0, max=3000, step=50, unit="ms", when={"fmm_enabled": True}),
                Lines("fmm_excluded", "Excluded apps", [], "Don't activate while these apps are focused (partial "
                      "names, one per line).", when={"fmm_enabled": True}, height=60),
            ]),
            Group("Mouse Highlighter", [
                Choice("hl_mode", "Style", "ripple", style="segmented",
                       options=[("ripple", "Ripple"), ("circle", "Circle"), ("spotlight", "Spotlight")]),
                Color("hl_primary", "Left button", "#BFFF00A6", alpha=True),
                Color("hl_secondary", "Right button", "#00BFFFA6", alpha=True),
                Color("hl_always", "Always highlight the pointer", "#FFFFFF00", "Set some opacity to keep a "
                      "circle around the pointer at all times.", alpha=True),
                Number("hl_radius", "Radius", 22, min=5, max=150, unit="px"),
                Number("hl_fade_delay", "Fade delay", 400, min=0, max=3000, step=50, unit="ms",
                       when={"hl_mode": ("circle", "spotlight")}),
                Number("hl_fade_duration", "Fade duration", 250, min=0, max=3000, step=50, unit="ms",
                       when={"hl_mode": ("circle", "spotlight")}),
                Number("hl_ripple_size", "Ripple size", 60, min=10, max=300, step=5, unit="px", when={"hl_mode": "ripple"}),
                Slider("hl_ripple_intensity", "Ripple intensity", 0.7, min=0.15, max=1.35, step=0.05, digits=2,
                       when={"hl_mode": "ripple"}),
                Number("hl_ripple_duration", "Ripple duration", 480, min=60, max=2000, step=20, unit="ms",
                       when={"hl_mode": "ripple"}),
                Switch("hl_follow", "Follow the pointer while held", True),
                Switch("hl_autostart", "Turn on when GlassToys starts", False),
            ]),
            Group("Crosshairs", [
                Color("ch_color", "Colour", "#FF2D55"),
                Slider("ch_opacity", "Opacity", 75, min=10, max=100, step=5, unit="%"),
                Number("ch_radius", "Centre gap", 20, min=0, max=200, unit="px"),
                Number("ch_thickness", "Thickness", 5, min=1, max=50, unit="px"),
                Color("ch_border_color", "Border colour", "#FFFFFF"),
                Number("ch_border_size", "Border size", 1, min=0, max=10, unit="px"),
                Choice("ch_orientation", "Lines", "both", style="segmented",
                       options=[("both", "Both"), ("horizontal", "Horizontal"), ("vertical", "Vertical")]),
                Switch("ch_fix_length", "Fixed length", False),
                Number("ch_fixed_length", "Length", 200, min=10, max=4000, step=10, unit="px", when={"ch_fix_length": True}),
                Slider("ch_glide_speed", "Gliding cursor speed", 6, "Pixels per frame for the gliding cursor's "
                       "sweeping line.", min=1, max=30, step=1),
                Switch("ch_autostart", "Turn on when GlassToys starts", False),
            ]),
            Group("Mouse Jump", [
                Number("mj_width", "Preview width", 1600, min=160, max=4000, step=20, unit="px"),
                Number("mj_height", "Preview height", 1200, min=120, max=4000, step=20, unit="px"),
                Choice("mj_style", "Preview style", "compact", style="segmented",
                       options=[("compact", "Compact"), ("bezelled", "Bezelled")]),
                Info("Click anywhere in the preview to jump there. Keys: 1–9 jump to that display, ←/→ cycle "
                     "displays, Home/End first/last, P primary, Esc close."),
            ]),
            Group("CursorWrap", [
                Switch("cw_enabled", "Wrap the pointer around screen edges", False,
                       "Push past one edge to appear at the opposite one."),
                Choice("cw_mode", "Directions", "both", style="segmented",
                       options=[("both", "Both"), ("horizontal", "Horizontal"), ("vertical", "Vertical")],
                       when={"cw_enabled": True}),
                Choice("cw_when", "When", "always", options=[("always", "Always"), ("ctrl", "Holding Ctrl"),
                                                             ("shift", "Holding Shift")], when={"cw_enabled": True}),
                Switch("cw_not_dragging", "Not while dragging", True, when={"cw_enabled": True}),
            ]),
            Group("Auto-hide Cursor", [
                Switch("ah_enabled", "Hide the pointer automatically", False),
                Switch("ah_on_typing", "Hide while typing", True, when={"ah_enabled": True}),
                Switch("ah_on_idle", "Hide when the mouse is idle", False, when={"ah_enabled": True}),
                Number("ah_idle", "Idle delay", 5, min=1, max=60, unit="s", when={"ah_enabled": True, "ah_on_idle": True}),
            ]),
        ]

    # ── lifecycle ──
    def start(self):
        self._sync_inputs()
        if self.s("hl_autostart") and not self.hl.active:
            self.hl.toggle()
        if self.s("ch_autostart") and not self.ch.active:
            self.ch.toggle(quiet=True)
        self._ensure_tick()

    def stop(self):
        if self.hl.active:
            self.hl.toggle()
        if self.ch.active:
            self.ch.toggle(quiet=True)
        self.ch.glide_stop()
        if self.fmm.win is not None:
            self.fmm.win.destroy()
            self.fmm.win = None
        for kind in ("keys", "buttons"):
            for owner in list(self.wants[kind]):
                self._want(kind, owner, False)
        self.app.x11.hide_cursor(False)
        if self.tick_src:
            GLib.source_remove(self.tick_src)
            self.tick_src = 0

    def on_setting(self, key, value):
        self._sync_inputs()
        self._ensure_tick()
        if key.startswith("ch_") and self.ch.active:
            self.ch.pos = None
            for a in self.ch.arms:
                a.queue_draw()

    def _sync_inputs(self):
        set_tap_key = getattr(self.app.input, "set_tap_key", None)   # GNOME Wayland backend
        if set_tap_key:
            set_tap_key("Control_R" if self.s("fmm_activation") == "double_right_ctrl" else "Control_L")
        fmm_keys = self.s("fmm_enabled") and self.s("fmm_activation").startswith("double")
        self.need_keys(self.fmm, fmm_keys or self.fmm.win is not None)
        ah = self.s("ah_enabled") and self.s("ah_on_typing")
        self.need_keys("autohide", ah)
        self.need_buttons("autohide", self.s("ah_enabled"))
        if not self.s("ah_enabled"):
            self.app.x11.hide_cursor(False)

    def need_keys(self, owner, on):
        self._want("keys", owner, on)

    def need_buttons(self, owner, on):
        self._want("buttons", owner, on)

    def _want(self, kind, owner, on):
        s = self.wants[kind]
        before = bool(s)
        (s.add if on else s.discard)(owner)
        sub = "key" if kind == "keys" else "button"
        cb = self._on_key if kind == "keys" else self._on_button
        if s and not before:
            self.app.subscribe_input(sub, cb)
        elif not s and before:
            self.app.unsubscribe_input(sub, cb)

    def _on_key(self, code, pressed):
        if self.s("fmm_enabled") or self.fmm.win is not None:
            self.fmm.on_key(code, pressed)
        if pressed and self.s("ah_enabled") and self.s("ah_on_typing"):
            x11 = self.app.x11
            if code not in {x11.keycode(m) for m in x11.MODIFIERS}:
                x11.hide_cursor(True)
                self.last_pos = x11.pointer()[:2]

    def _on_button(self, code, pressed):
        self.fmm.on_button(code, pressed)
        self.hl.on_button(code, pressed)
        if self.s("ah_enabled"):
            self.app.x11.hide_cursor(False)
            self.last_input = time.monotonic()

    def _needs_tick(self):
        return (self.fmm.win is not None or (self.s("fmm_enabled") and self.s("fmm_activation") == "shake") or
                self.hl.active or self.ch.active or self.s("cw_enabled") or self.s("ah_enabled"))

    def _ensure_tick(self):
        if self._needs_tick() and not self.tick_src:
            self.tick_src = GLib.timeout_add(16, self._tick, priority=GLib.PRIORITY_HIGH_IDLE)

    def _tick(self):
        if not self._needs_tick():
            self.tick_src = 0
            return False
        x, y, mask = self.app.x11.pointer()
        self.fmm.tick(x, y)
        self.hl.tick(x, y)
        self.ch.tick(x, y)
        if self.s("cw_enabled"):
            self._wrap(x, y, mask)
        if self.s("ah_enabled"):
            self._autohide(x, y)
        return True

    def _wrap(self, x, y, mask):
        if self.s("cw_not_dragging") and mask & (Gdk.ModifierType.BUTTON1_MASK | Gdk.ModifierType.BUTTON3_MASK):
            return
        when = self.s("cw_when")
        if when == "ctrl" and not mask & Gdk.ModifierType.CONTROL_MASK:
            return
        if when == "shift" and not mask & Gdk.ModifierType.SHIFT_MASK:
            return
        sw, sh = capture.screen_size()
        mode = self.s("cw_mode")
        nx, ny = x, y
        if mode in ("both", "horizontal"):
            if x <= 0:
                nx = sw - 3
            elif x >= sw - 1:
                nx = 2
        if mode in ("both", "vertical"):
            if y <= 0:
                ny = sh - 3
            elif y >= sh - 1:
                ny = 2
        if (nx, ny) != (x, y):
            self.app.x11.warp(nx, ny)

    def _autohide(self, x, y):
        now = time.monotonic()
        if self.last_pos is not None and abs(x - self.last_pos[0]) + abs(y - self.last_pos[1]) > 3:
            self.app.x11.hide_cursor(False)
            self.last_input = now
        self.last_pos = (x, y)
        if self.s("ah_on_idle") and now - self.last_input > self.s("ah_idle"):
            self.app.x11.hide_cursor(True)

    def status(self):
        on = [n for n, a in (("highlighter", self.hl.active), ("crosshairs", self.ch.active)) if a]
        return ("On: " + ", ".join(on)) if on else None

    # ── actions ──
    def do_find(self, **_):
        self.fmm.show()
        self._ensure_tick()
        return True

    def do_highlighter(self, **_):
        self.hl.toggle()
        self._ensure_tick()
        return self.hl.active

    def do_crosshairs(self, **_):
        self.ch.toggle()
        self._ensure_tick()
        return self.ch.active

    def do_glide(self, **_):
        self.ch.glide_step()
        return True

    def do_jump(self, **_):
        if self.jumpwin is not None:
            self.jumpwin.close_jump()
            self.jumpwin = None
            return True
        self.jumpwin = JumpWindow(self)
        self.jumpwin.connect("destroy", lambda *_: setattr(self, "jumpwin", None))
        self.jumpwin.open()
        return True

    def tray_items(self):
        from .. import tray
        return [tray.MenuItem("Find my mouse", self.do_find),
                tray.MenuItem("Mouse Highlighter", self.do_highlighter, checked=self.hl.active),
                tray.MenuItem("Crosshairs", self.do_crosshairs, checked=self.ch.active),
                tray.MenuItem("Mouse Jump", self.do_jump)]
