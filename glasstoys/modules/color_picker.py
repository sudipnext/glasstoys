"""Color Picker: pick any pixel on screen with a magnifying loupe, then copy it in any format."""

import json
import os
import time

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
import cairo
from gi.repository import Gdk, GLib, Gtk

from .. import capture, colors, glass, util
from ..config import DATA_DIR, atomic_write_json, load_json
from ..glass import button, label, scrolled
from ..overlay import ScreenOverlay, draw_pill
from .base import Action, Choice, Group, Info, Lines, Module, Number, Switch

HISTORY_FILE = os.path.join(DATA_DIR, "colors.json")


class PickerOverlay(ScreenOverlay):
    needs_pixels = True

    def __init__(self, module):
        super().__init__(module.app, cursor=None)
        self.m = module
        self.zoom = int(module.s("zoom"))
        self.px, self.py = int(self.mx), int(self.my)
        if self.frozen is None:
            self.n = self.shot.get_n_channels()
            self.stride = self.shot.get_rowstride()
            self.pixels = self.shot.get_pixels()

    def color_at(self, x, y):
        if self.frozen is not None:
            return self.frozen.color_at(x, y)
        x = max(0, min(self.sw - 1, int(x)))
        y = max(0, min(self.sh - 1, int(y)))
        o = y * self.stride + x * self.n
        return self.pixels[o], self.pixels[o + 1], self.pixels[o + 2]

    def paint(self, cr):
        cr.set_source_surface(self.shot_surface, 0, 0)
        cr.paint()
        r, g, b = self.color_at(self.px, self.py)
        R = 78                         # loupe radius
        z = self.zoom
        if self.frozen is not None:     # the loupe needs the real pixels around the pointer
            k = R / z + 2
            self.frozen.ensure(self.px - k, self.py - k, 2 * k, 2 * k)
        lx, ly = self.px + 28, self.py + 28
        if lx + 2 * R > self.sw:
            lx = self.px - 28 - 2 * R
        if ly + 2 * R + 46 > self.sh:
            ly = self.py - 28 - 2 * R - 46
        cx, cy = lx + R, ly + R
        # shadow + glass ring
        glass.paint_shadow(cr, lx, ly, 2 * R, 2 * R, R, spread=18, alpha=0.5, dy=8)
        cr.save()
        cr.arc(cx, cy, R, 0, 6.2832)
        cr.clip()
        cr.translate(cx, cy)
        cr.scale(z, z)
        cr.translate(-(self.px + 0.5), -(self.py + 0.5))
        cr.set_source_surface(self.shot_surface, 0, 0)
        cr.get_source().set_filter(cairo.FILTER_NEAREST)
        cr.paint()
        cr.restore()
        if z >= 8:                     # pixel grid
            cr.save()
            cr.arc(cx, cy, R, 0, 6.2832)
            cr.clip()
            cr.set_source_rgba(0, 0, 0, 0.18)
            cr.set_line_width(1)
            off = -z / 2
            k = int(R / z) + 2
            for i in range(-k, k + 1):
                x = cx + off + i * z
                cr.move_to(x, cy - R)
                cr.line_to(x, cy + R)
                y = cy + off + i * z
                cr.move_to(cx - R, y)
                cr.line_to(cx + R, y)
            cr.stroke()
            cr.restore()
        # the picked pixel
        cr.rectangle(cx - z / 2, cy - z / 2, z, z)
        lum = colors.relative_luminance(r, g, b)
        cr.set_source_rgba(*((0, 0, 0, 0.9) if lum > 0.5 else (1, 1, 1, 0.95)))
        cr.set_line_width(2)
        cr.stroke()
        cr.arc(cx, cy, R, 0, 6.2832)
        cr.set_source_rgba(r / 255, g / 255, b / 255, 1)
        cr.set_line_width(7)
        cr.stroke()
        cr.arc(cx, cy, R + 3.5, 0, 6.2832)
        cr.set_source_rgba(1, 1, 1, 0.65)
        cr.set_line_width(1.2)
        cr.stroke()
        # value pill
        fmt = self.m.s("default_format")
        text = GLib.markup_escape_text(colors.format_color(fmt, r, g, b, self.m.s("custom_formats_parsed")))
        if self.m.s("show_name"):
            text += f"  <span alpha='65%'>{GLib.markup_escape_text(colors.color_name(r, g, b))}</span>"
        x0, y0, w0, h0 = draw_pill(cr, "      " + text, cx, ly + 2 * R + 12, font="Sans Bold 10", pad_x=12, pad_y=7)
        glass.rounded_rect(cr, x0 + 8, y0 + (h0 - 16) / 2, 22, 16, 5)
        cr.set_source_rgb(r / 255, g / 255, b / 255)
        cr.fill_preserve()
        cr.set_source_rgba(1, 1, 1, 0.5)
        cr.set_line_width(1)
        cr.stroke()
        mon = capture.monitor_at(self.px, self.py)
        draw_pill(cr, "Click to pick  ·  scroll to zoom  ·  arrows nudge  ·  middle-click copies and closes  ·  Esc",
                  mon["x"] + mon["width"] / 2, mon["y"] + mon["height"] - 54, font="Sans 9.5", pad_x=16, pad_y=7,
                  alpha=0.6)

    def on_motion(self, e):
        self.px, self.py = int(e.x), int(e.y)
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
        steps = [2, 4, 6, 8, 10, 14, 20, 28, 40]
        i = min(range(len(steps)), key=lambda k: abs(steps[k] - self.zoom))
        self.zoom = steps[max(0, min(len(steps) - 1, i + d))]
        self.m.config.set(self.m.id, "zoom", self.zoom, notify=False)
        self.queue_draw()
        return True

    def on_press(self, e):
        if e.button == 3:
            self.cancel()
        elif e.button == 2:
            self.pick(open_editor=False)
        elif e.button == 1:
            self.pick(open_editor=self.m.s("left_click") == "editor")
        return True

    def on_key(self, e):
        k = e.keyval
        step = 10 if e.state & Gdk.ModifierType.SHIFT_MASK else 1
        moves = {Gdk.KEY_Left: (-step, 0), Gdk.KEY_Right: (step, 0), Gdk.KEY_Up: (0, -step), Gdk.KEY_Down: (0, step)}
        if k in moves:
            dx, dy = moves[k]
            self.px = max(0, min(self.sw - 1, self.px + dx))
            self.py = max(0, min(self.sh - 1, self.py + dy))
            self.app.x11.warp(self.px, self.py)
            self.queue_draw()
        elif k in (Gdk.KEY_Return, Gdk.KEY_KP_Enter, Gdk.KEY_space):
            self.pick(open_editor=self.m.s("left_click") == "editor")
        elif k == Gdk.KEY_c and e.state & Gdk.ModifierType.CONTROL_MASK:
            self.pick(open_editor=False)
        elif k == Gdk.KEY_Escape:
            self.cancel()
        elif k in (Gdk.KEY_plus, Gdk.KEY_equal, Gdk.KEY_KP_Add):
            self.zoom = min(40, self.zoom + 2)
            self.queue_draw()
        elif k in (Gdk.KEY_minus, Gdk.KEY_KP_Subtract):
            self.zoom = max(2, self.zoom - 2)
            self.queue_draw()
        return True

    def pick(self, open_editor):
        rgb = self.color_at(self.px, self.py)
        self.close()
        GLib.idle_add(lambda: (self.m.picked(rgb, open_editor), False)[1])


class Swatch(Gtk.DrawingArea):
    def __init__(self, rgb, size=(28, 28), radius=8, on_click=None, tooltip=None):
        super().__init__()
        self.rgb, self.radius = rgb, radius
        self.set_size_request(*size)
        self.connect("draw", self._draw)
        if on_click:
            self.add_events(Gdk.EventMask.BUTTON_PRESS_MASK)
            self.connect("button-press-event", lambda _w, e: on_click(e) or True)
        if tooltip:
            self.set_tooltip_text(tooltip)

    def _draw(self, _w, cr):
        a = self.get_allocation()
        glass.rounded_rect(cr, 1, 1, a.width - 2, a.height - 2, self.radius)
        cr.set_source_rgb(*(c / 255 for c in self.rgb))
        cr.fill_preserve()
        cr.set_source_rgba(1, 1, 1, 0.28)
        cr.set_line_width(1)
        cr.stroke()


class EditorWindow(glass.GlassWindow):
    def __init__(self, module):
        super().__init__(kind="app", radius=24, shadow=32, title="Color Picker")
        self.m = module
        self.set_wmclass("glasstoys-colors", "GlassToys")
        self.set_glass_size(880, 600)
        self.set_position(Gtk.WindowPosition.CENTER)
        self.rgb = (10, 132, 255)
        self._lock = False
        self.header.end.pack_start(button("Pick a colour", "color-select-symbolic", "accent", "small", "pill",
                                          cb=self.pick_again), False, False, 0)
        root = Gtk.Box(spacing=16)
        root.set_margin_start(18)
        root.set_margin_end(18)
        root.set_margin_bottom(18)
        # history
        hist = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        hist.get_style_context().add_class("card")
        hist.set_size_request(96, -1)
        t = label("History", "section", xalign=0.5)
        t.set_margin_top(12)
        hist.pack_start(t, False, False, 0)
        self.hist_box = Gtk.FlowBox()
        self.hist_box.set_selection_mode(Gtk.SelectionMode.NONE)
        self.hist_box.set_max_children_per_line(2)
        self.hist_box.set_min_children_per_line(2)
        self.hist_box.set_column_spacing(6)
        self.hist_box.set_row_spacing(6)
        self.hist_box.set_margin_start(10)
        self.hist_box.set_margin_end(10)
        self.hist_box.set_valign(Gtk.Align.START)
        hist.pack_start(scrolled(self.hist_box), True, True, 0)
        hb = Gtk.Box(spacing=2)
        hb.set_halign(Gtk.Align.CENTER)
        hb.set_margin_bottom(10)
        hb.pack_start(button(None, "document-save-symbolic", "flat", "circular", "dim", tooltip="Export history…",
                             cb=self.export), False, False, 0)
        hb.pack_start(button(None, "edit-clear-all-symbolic", "flat", "circular", "dim", tooltip="Clear history",
                             cb=self.clear), False, False, 0)
        hist.pack_start(hb, False, False, 0)
        root.pack_start(hist, False, False, 0)
        # main
        main = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        top = Gtk.Box(spacing=16)
        self.big = Gtk.DrawingArea()
        self.big.set_size_request(190, 150)
        self.big.connect("draw", self._draw_big)
        top.pack_start(self.big, False, False, 0)
        info = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.name = label("", "title-2")
        self.hexlbl = label("", "dim", "mono")
        info.pack_start(self.name, False, False, 0)
        info.pack_start(self.hexlbl, False, False, 0)
        self.contrast = Gtk.Box(spacing=6)
        info.pack_start(self.contrast, False, False, 4)
        self.shade_box = Gtk.Box(spacing=6)
        info.pack_start(label("Similar colours", "section"), False, False, 2)
        info.pack_start(self.shade_box, False, False, 0)
        top.pack_start(info, True, True, 0)
        main.pack_start(top, False, False, 0)
        # adjust
        adj = Gtk.Grid(column_spacing=10, row_spacing=4)
        self.sliders = {}
        for i, (key, lab, mx) in enumerate((("h", "Hue", 360), ("s", "Saturation", 100), ("v", "Brightness", 100),
                                            ("r", "Red", 255), ("g", "Green", 255), ("b", "Blue", 255))):
            col, rw = (0, i) if i < 3 else (3, i - 3)
            adj.attach(label(lab, "dim", "caption"), col, rw, 1, 1)
            sc = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 0, mx, 1)
            sc.set_draw_value(False)
            sc.set_hexpand(True)
            sc.connect("value-changed", self._slid, key)
            adj.attach(sc, col + 1, rw, 1, 1)
            val = label("", "caption", "numeric")
            val.set_width_chars(4)
            adj.attach(val, col + 2, rw, 1, 1)
            self.sliders[key] = (sc, val)
        main.pack_start(glass.card(self._pad(adj)), False, False, 0)
        # formats
        self.formats = Gtk.ListBox()
        self.formats.set_selection_mode(Gtk.SelectionMode.NONE)
        fc = Gtk.Box()
        fc.get_style_context().add_class("card")
        fc.pack_start(scrolled(self.formats), True, True, 0)
        main.pack_start(fc, True, True, 0)
        root.pack_start(main, True, True, 0)
        self.body.pack_start(root, True, True, 0)
        self.connect("delete-event", lambda *_: (self.fade_out(self.hide), True)[1])
        self.connect("key-press-event", self._key)
        self.reload_history()

    @staticmethod
    def _pad(w):
        w.set_margin_start(14)
        w.set_margin_end(14)
        w.set_margin_top(10)
        w.set_margin_bottom(10)
        return w

    def _key(self, _w, ev):
        if ev.keyval == Gdk.KEY_Escape or (ev.state & Gdk.ModifierType.CONTROL_MASK and ev.keyval == Gdk.KEY_w):
            self.close()
            return True
        return False

    def _draw_big(self, _w, cr):
        a = self.big.get_allocation()
        glass.paint_shadow(cr, 4, 4, a.width - 8, a.height - 8, 22, spread=10, alpha=0.3, dy=4)
        glass.rounded_rect(cr, 4, 4, a.width - 8, a.height - 8, 22)
        cr.set_source_rgb(*(c / 255 for c in self.rgb))
        cr.fill_preserve()
        g = cairo.LinearGradient(0, 4, 0, a.height)
        g.add_color_stop_rgba(0, 1, 1, 1, 0.28)
        g.add_color_stop_rgba(0.45, 1, 1, 1, 0.0)
        cr.set_source(g)
        cr.fill_preserve()
        cr.set_source_rgba(1, 1, 1, 0.35)
        cr.set_line_width(1)
        cr.stroke()

    def set_color(self, rgb, from_slider=None):
        self.rgb = tuple(int(c) for c in rgb)
        r, g, b = self.rgb
        self.name.set_text(colors.color_name(r, g, b))
        self.hexlbl.set_text(colors.format_color("HEX", r, g, b))
        self.big.queue_draw()
        for ch in self.contrast.get_children():
            self.contrast.remove(ch)
        for bg, nm in (((255, 255, 255), "on white"), ((0, 0, 0), "on black")):
            ratio = colors.contrast(self.rgb, bg)
            grade = colors.wcag_grade(ratio)
            lb = label(f"{ratio:.1f}:1 {nm} · {grade}", "badge",
                       "green" if grade.startswith("AA") and grade != "AA large" else "orange" if grade == "AA large" else "red")
            lb.set_tooltip_text("WCAG contrast for normal text")
            self.contrast.pack_start(lb, False, False, 0)
        self.contrast.show_all()
        for ch in self.shade_box.get_children():
            self.shade_box.remove(ch)
        for sh in colors.shades(r, g, b, n=3, step=0.22):
            self.shade_box.pack_start(Swatch(sh, (30, 30), 9, on_click=lambda e, sh=sh: self.choose(sh),
                                             tooltip=colors.format_color("HEX", *sh)), False, False, 0)
        self.shade_box.show_all()
        if from_slider is None or from_slider in "rgb":
            h, s, v = colors.to_hsv(r, g, b)
            self._set_sliders(h=h, s=s, v=v)
        if from_slider is None or from_slider in "hsv":
            self._set_sliders(r=r, g=g, b=b)
        self._fill_formats()

    def _set_sliders(self, **vals):
        self._lock = True
        for k, v in vals.items():
            sc, lb = self.sliders[k]
            sc.set_value(v)
            lb.set_text(f"{round(v)}")
        self._lock = False

    def _slid(self, sc, key):
        self.sliders[key][1].set_text(f"{round(sc.get_value())}")
        if self._lock:
            return
        if key in "rgb":
            rgb = tuple(round(self.sliders[k][0].get_value()) for k in "rgb")
        else:
            import colorsys
            h, s, v = (self.sliders[k][0].get_value() for k in "hsv")
            rgb = tuple(round(c * 255) for c in colorsys.hsv_to_rgb(h / 360, s / 100, v / 100))
        self.set_color(rgb, from_slider=key)

    def _fill_formats(self):
        for ch in self.formats.get_children():
            self.formats.remove(ch)
        r, g, b = self.rgb
        for fid, lab in self.m.enabled_formats():
            value = colors.format_color(fid, r, g, b, self.m.s("custom_formats_parsed"))
            row = Gtk.Box(spacing=10)
            self._pad(row).set_margin_top(6)
            row.set_margin_bottom(6)
            n = label(lab, "dim", "caption")
            n.set_width_chars(12)
            row.pack_start(n, False, False, 0)
            v = label(value, "mono", selectable=True, ellipsize=True)
            row.pack_start(v, True, True, 0)
            row.pack_end(button(None, "edit-copy-symbolic", "flat", "circular", tooltip=f"Copy {lab}",
                                cb=lambda value=value: self.copy(value)), False, False, 0)
            lr = Gtk.ListBoxRow()
            lr.add(row)
            self.formats.add(lr)
        self.formats.show_all()

    def copy(self, value):
        util.set_clipboard_text(value)
        self.m.osd("Copied", value, swatch=tuple(c / 255 for c in self.rgb))

    def choose(self, rgb):
        self.set_color(rgb)
        self.m.add_history(rgb)
        self.reload_history()

    def reload_history(self):
        for ch in self.hist_box.get_children():
            self.hist_box.remove(ch)
        for entry in self.m.history:
            rgb = tuple(entry["rgb"])
            sw = Swatch(rgb, (32, 32), 9, on_click=lambda e, rgb=rgb: self._hist_click(e, rgb),
                        tooltip=f"{colors.format_color('HEX', *rgb)} · {colors.color_name(*rgb)}")
            self.hist_box.add(sw)
        self.hist_box.show_all()

    def _hist_click(self, e, rgb):
        if e.button == 3:
            menu = Gtk.Menu()
            for text, cb in (("Copy", lambda *_: self.copy(self.m.format_default(rgb))),
                             ("Remove", lambda *_: (self.m.remove_history(rgb), self.reload_history()))):
                it = Gtk.MenuItem(label=text)
                it.connect("activate", cb)
                menu.append(it)
            menu.show_all()
            menu.popup_at_pointer(e)
        else:
            self.set_color(rgb)

    def pick_again(self):
        self.hide()
        GLib.timeout_add(160, lambda: (self.m.do_pick(), False)[1])

    def clear(self):
        self.m.history = []
        self.m.save_history()
        self.reload_history()

    def export(self):
        dlg = Gtk.FileChooserNative.new("Export colour history", self, Gtk.FileChooserAction.SAVE, "Export", None)
        dlg.set_current_name("colors.gpl")
        for name, pat in (("GIMP / Inkscape palette (.gpl)", "*.gpl"), ("CSS variables (.css)", "*.css"),
                          ("JSON (.json)", "*.json"), ("Text, grouped by colour (.txt)", "*.txt")):
            f = Gtk.FileFilter()
            f.set_name(name)
            f.add_pattern(pat)
            dlg.add_filter(f)
        dlg.set_do_overwrite_confirmation(True)
        if dlg.run() == Gtk.ResponseType.ACCEPT:
            path = dlg.get_filename()
            self.m.export(path)
            self.m.osd("History exported", os.path.basename(path), icon="document-save-symbolic")


class ColorPicker(Module):
    id = "color_picker"
    name = "Color Picker"
    icon = "color-select-symbolic"
    gradient = "purple"
    summary = "Pick any colour on screen and copy it as HEX, RGB, HSL, Lab and more."
    description = ("Press the shortcut and a magnifying loupe follows your pointer. Click to pick: the colour "
                   "is copied in your favourite format and saved to a history. The editor fine-tunes colours, "
                   "suggests shades, checks contrast and exports palettes.")
    actions = [Action("pick", "Pick a colour", "<Shift><Super>c"),
               Action("editor", "Open the colour editor", "")]

    def __init__(self, app):
        super().__init__(app)
        self.history = load_json(HISTORY_FILE, {"history": []}).get("history", [])
        self.editor = None

    def schema(self):
        fmt_opts = [(k, v[0]) for k, v in colors.FORMATS.items()]
        return [
            Group("Activation", [
                Choice("activation", "When the shortcut is pressed", "pick", options=[
                    ("pick", "Pick a colour first"), ("editor", "Open the editor")]),
                Choice("left_click", "Left click", "copy", options=[
                    ("copy", "Pick and copy"), ("editor", "Pick and open the editor")],
                    desc="Middle-click always picks, copies and closes. Right-click or Esc cancels."),
            ]),
            Group("Picking", [
                Choice("default_format", "Copy as", "HEX", options=fmt_opts),
                Switch("show_name", "Show the colour name", True),
                Number("history_size", "Colours to remember", 20, min=5, max=100, step=5),
            ]),
            Group("Custom formats", [
                Lines("custom_formats", "Your formats", ["Swift = UIColor(red: %Ref, green: %Grf, blue: %Blf, alpha: 1)"],
                      "One per line as “Name = template”. Parameters: %Re %Gr %Bl %Al (RGB), %Hu %Sl %Lv (HSL), "
                      "%Sb %Va (HSV), %Cy %Ma %Ye %Bk (CMYK), %Lc %Lu %Lb (Lab), %Xv %Yv %Zv (XYZ), %Dv (decimal), "
                      "%Na (name). Add x/X for hex, f/F for 0–1 floats, e.g. #%ReX%GrX%BlX.", height=90),
            ]),
            Group("Editor formats", [Info("Choose which formats the editor lists below.")]),
        ]

    def extra_defaults(self):
        return {"zoom": 10, "formats": list(colors.DEFAULT_ENABLED)}

    def extra_page(self):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        grid = Gtk.FlowBox()
        grid.set_selection_mode(Gtk.SelectionMode.NONE)
        grid.set_max_children_per_line(3)
        grid.set_min_children_per_line(3)
        grid.set_margin_start(12)
        grid.set_margin_end(12)
        grid.set_margin_top(10)
        grid.set_margin_bottom(10)
        enabled = set(self.s("formats"))
        for fid, (lab, _fn) in colors.FORMATS.items():
            cb = Gtk.CheckButton(label=lab)
            cb.set_active(fid in enabled)

            def toggled(c, fid=fid):
                cur = [f for f in self.s("formats") if f != fid]
                if c.get_active():
                    order = list(colors.FORMATS)
                    cur.append(fid)
                    cur.sort(key=lambda f: order.index(f) if f in order else 999)
                self.set("formats", cur)
                if self.editor is not None:
                    self.editor._fill_formats()
            cb.connect("toggled", toggled)
            grid.add(cb)
        c = glass.card(grid)
        box.pack_start(c, False, False, 0)
        return box

    def s(self, key):
        if key == "custom_formats_parsed":
            out = []
            for ln in self.config.get(self.id, "custom_formats") or []:
                if "=" in ln:
                    name, fmt = ln.split("=", 1)
                    out.append({"id": "custom:" + name.strip(), "name": name.strip(), "format": fmt.strip()})
            return out
        return super().s(key)

    def enabled_formats(self):
        out = [(f, colors.FORMATS[f][0]) for f in self.s("formats") if f in colors.FORMATS]
        out += [(c["id"], c["name"]) for c in self.s("custom_formats_parsed")]
        return out

    def format_default(self, rgb):
        return colors.format_color(self.s("default_format"), *rgb, self.s("custom_formats_parsed"))

    # history
    def save_history(self):
        atomic_write_json(HISTORY_FILE, {"history": self.history})

    def add_history(self, rgb):
        rgb = list(rgb)
        self.history = [h for h in self.history if h["rgb"] != rgb]
        self.history.insert(0, {"rgb": rgb, "time": time.time()})
        del self.history[int(self.s("history_size")):]
        self.save_history()

    def remove_history(self, rgb):
        self.history = [h for h in self.history if tuple(h["rgb"]) != tuple(rgb)]
        self.save_history()

    def export(self, path):
        ext = os.path.splitext(path)[1].lower()
        rows = [tuple(h["rgb"]) for h in self.history]
        if ext == ".gpl":
            text = "GIMP Palette\nName: GlassToys\nColumns: 8\n#\n" + "".join(
                f"{r:3d} {g:3d} {b:3d}\t{colors.color_name(r, g, b)}\n" for r, g, b in rows)
        elif ext == ".css":
            text = ":root {\n" + "".join(f"  --color-{i + 1}: {colors.format_color('HEX', *c)}; /* "
                                         f"{colors.color_name(*c)} */\n" for i, c in enumerate(rows)) + "}\n"
        elif ext == ".json":
            text = json.dumps([{fid: colors.format_color(fid, *c, self.s("custom_formats_parsed"))
                                for fid, _ in self.enabled_formats()} for c in rows], indent=2)
        else:
            text = "\n\n".join("\n".join(f"{lab}: {colors.format_color(fid, *c, self.s('custom_formats_parsed'))}"
                                         for fid, lab in self.enabled_formats()) for c in rows) + "\n"
        with open(path, "w") as f:
            f.write(text)

    # flow
    def picked(self, rgb, open_editor):
        self.add_history(rgb)
        value = self.format_default(rgb)
        util.set_clipboard_text(value)
        sub = colors.color_name(*rgb) if self.s("show_name") else None
        if open_editor:
            self.do_editor(rgb=rgb)
        else:
            self.osd(f"Copied {value}", sub, swatch=tuple(c / 255 for c in rgb))

    def do_pick(self, **_):
        if self.s("activation") == "editor" and (self.editor is None or not self.editor.get_visible()):
            return self.do_editor()
        PickerOverlay(self).open()
        return True

    def do_editor(self, rgb=None, **_):
        if self.editor is None:
            self.editor = EditorWindow(self)
            self.editor.connect("destroy", lambda *_: setattr(self, "editor", None))
        if rgb is None and self.history:
            rgb = tuple(self.history[0]["rgb"])
        self.editor.reload_history()
        self.editor.set_color(rgb or (10, 132, 255))
        if not self.editor.get_visible():
            self.editor.fade_in()
        self.editor.present()
        return True

    def stop(self):
        if self.editor is not None:
            self.editor.destroy()

    def status(self):
        if self.history:
            return colors.format_color("HEX", *self.history[0]["rgb"])
        return None
