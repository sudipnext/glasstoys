"""OCR: a workspace for recognising text in screenshots, photos and scans."""

import os

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
import cairo
from gi.repository import Gdk, GdkPixbuf, GLib, Gtk

from .. import glass, ocr_engine, util
from ..glass import button, label, scrolled
from ..overlay import RegionSelector
from .base import Action, Choice, Group, Module, Switch
from .text_extractor import language_options

IMAGE_TYPES = ("png", "jpg", "jpeg", "webp", "bmp", "tif", "tiff", "gif", "pnm", "ppm", "pgm")


class ImageView(Gtk.DrawingArea):
    """Scaled image with the recognised word boxes drawn over it."""

    def __init__(self, on_drop):
        super().__init__()
        self.pixbuf = None
        self.surface = None
        self.words = []
        self.show_boxes = True
        self.hover = None
        self.on_drop = on_drop
        self.add_events(Gdk.EventMask.POINTER_MOTION_MASK | Gdk.EventMask.LEAVE_NOTIFY_MASK)
        self.connect("draw", self._draw)
        self.connect("motion-notify-event", self._motion)
        self.connect("leave-notify-event", lambda *_: (setattr(self, "hover", None), self.queue_draw()))
        self.drag_dest_set(Gtk.DestDefaults.ALL, [], Gdk.DragAction.COPY)
        self.drag_dest_add_uri_targets()
        self.drag_dest_add_image_targets()
        self.connect("drag-data-received", self._dropped)

    def set_image(self, pb):
        self.pixbuf = pb
        self.surface = glass.capture.pixbuf_to_surface(pb) if pb is not None else None
        self.words = []
        self.queue_draw()

    def _geom(self):
        a = self.get_allocation()
        if self.pixbuf is None:
            return 0, 0, 1
        iw, ih = self.pixbuf.get_width(), self.pixbuf.get_height()
        k = min((a.width - 24) / iw, (a.height - 24) / ih, 2.0)
        return (a.width - iw * k) / 2, (a.height - ih * k) / 2, k

    def _draw(self, _w, cr):
        a = self.get_allocation()
        if self.surface is None:
            glass.rounded_rect(cr, 12, 12, a.width - 24, a.height - 24, 18)
            cr.set_source_rgba(1, 1, 1, 0.05)
            cr.fill_preserve()
            cr.set_dash([6, 6])
            cr.set_source_rgba(1, 1, 1, 0.25)
            cr.set_line_width(1.5)
            cr.stroke()
            cr.set_dash([])
            pb = glass.symbolic_pixbuf("image-x-generic-symbolic", 48, (1, 1, 1, 0.45))
            if pb:
                Gdk.cairo_set_source_pixbuf(cr, pb, a.width / 2 - 24, a.height / 2 - 52)
                cr.paint()
            from ..overlay import draw_pill
            draw_pill(cr, "Drop an image, paste one, or capture the screen", a.width / 2, a.height / 2 + 10,
                      font="Sans 10.5", alpha=0.5)
            return
        ox, oy, k = self._geom()
        iw, ih = self.pixbuf.get_width(), self.pixbuf.get_height()
        cr.save()
        glass.rounded_rect(cr, ox, oy, iw * k, ih * k, 10)
        cr.clip()
        cr.translate(ox, oy)
        cr.scale(k, k)
        cr.set_source_surface(self.surface, 0, 0)
        cr.get_source().set_filter(cairo.FILTER_GOOD)
        cr.paint()
        cr.restore()
        if self.show_boxes and self.words:
            acc = glass.THEME.accent
            for w in self.words:
                x, y = ox + w.x * k, oy + w.y * k
                glass.rounded_rect(cr, x - 1, y - 1, w.w * k + 2, w.h * k + 2, 3)
                if w is self.hover:
                    cr.set_source_rgba(*acc, 0.35)
                    cr.fill_preserve()
                    cr.set_source_rgba(*acc, 1)
                else:
                    low = w.conf < 60
                    cr.set_source_rgba(1, 0.62, 0.04, 0.85) if low else cr.set_source_rgba(*acc, 0.55)
                cr.set_line_width(1.2)
                cr.stroke()
        if self.hover is not None:
            from ..overlay import draw_pill
            draw_pill(cr, f"{GLib.markup_escape_text(self.hover.text)}   <span alpha='60%'>"
                          f"{self.hover.conf:.0f}%</span>", a.width / 2, a.height - 40, font="Sans 10")

    def _motion(self, _w, ev):
        if not self.words:
            return
        ox, oy, k = self._geom()
        x, y = (ev.x - ox) / k, (ev.y - oy) / k
        hit = None
        for w in self.words:
            if w.x <= x <= w.x + w.w and w.y <= y <= w.y + w.h:
                hit = w
                break
        if hit is not self.hover:
            self.hover = hit
            self.queue_draw()

    def _dropped(self, _w, _ctx, _x, _y, data, _info, _time):
        uris = data.get_uris()
        if uris:
            path = GLib.filename_from_uri(uris[0])[0]
            self.on_drop(path=path)
            return
        pb = data.get_pixbuf()
        if pb is not None:
            self.on_drop(pixbuf=pb)


class OcrWindow(glass.GlassWindow):
    def __init__(self, module):
        super().__init__(kind="app", radius=24, shadow=32, title="OCR")
        self.m = module
        self.set_wmclass("glasstoys-ocr", "GlassToys")
        self.set_glass_size(1060, 680)
        self.set_position(Gtk.WindowPosition.CENTER)
        self.image_path = None
        self.result = None
        self.busy = False
        self.header.title.set_text("OCR")

        tools = Gtk.Box(spacing=6)
        tools.set_margin_start(18)
        tools.set_margin_end(18)
        tools.set_margin_bottom(10)
        tools.pack_start(button("Capture", "camera-photo-symbolic", "accent", "small", tooltip="Select a screen region",
                                cb=self.capture), False, False, 0)
        tools.pack_start(button("Open…", "document-open-symbolic", "small", cb=self.open_file), False, False, 0)
        tools.pack_start(button("Paste", "edit-paste-symbolic", "small", tooltip="Use the image on the clipboard",
                                cb=self.paste_image), False, False, 0)
        self.lang = Gtk.ComboBoxText()
        for val, text in language_options():
            self.lang.append(val, text)
        self.lang.set_active_id(module.s("language"))
        self.lang.connect("changed", lambda c: (module.set("language", c.get_active_id()), self.rerun()))
        self.mode = Gtk.ComboBoxText()
        for val, text in (("auto", "Automatic layout"), ("block", "Single block"), ("column", "Single column"),
                          ("line", "Single line"), ("sparse", "Scattered text")):
            self.mode.append(val, text)
        self.mode.set_active_id(module.s("mode"))
        self.mode.connect("changed", lambda c: (module.set("mode", c.get_active_id()), self.rerun()))
        tools.pack_end(self.mode, False, False, 0)
        tools.pack_end(self.lang, False, False, 0)
        self.body.pack_start(tools, False, False, 0)

        panes = Gtk.Box(spacing=14)
        panes.set_margin_start(18)
        panes.set_margin_end(18)
        panes.set_margin_bottom(18)
        left = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        left.get_style_context().add_class("card")
        self.view = ImageView(self.load)
        left.pack_start(self.view, True, True, 0)
        lb = Gtk.Box(spacing=8)
        lb.set_margin_start(12)
        lb.set_margin_end(12)
        lb.set_margin_bottom(10)
        self.boxes = Gtk.CheckButton(label="Show word boxes")
        self.boxes.set_active(True)
        self.boxes.connect("toggled", lambda b: (setattr(self.view, "show_boxes", b.get_active()), self.view.queue_draw()))
        lb.pack_start(self.boxes, False, False, 0)
        self.img_info = label("", "faint", "small")
        lb.pack_end(self.img_info, False, False, 0)
        left.pack_start(lb, False, False, 0)
        panes.pack_start(left, True, True, 0)

        right = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        right.set_size_request(400, -1)
        stats = Gtk.Box(spacing=8)
        self.title = label("Text", "title-3")
        stats.pack_start(self.title, False, False, 0)
        self.spinner = Gtk.Spinner()
        stats.pack_start(self.spinner, False, False, 0)
        self.conf = label("", "badge")
        self.conf.set_no_show_all(True)
        stats.pack_end(self.conf, False, False, 0)
        self.counts = label("", "dim", "caption")
        stats.pack_end(self.counts, False, False, 0)
        right.pack_start(stats, False, False, 0)
        ed = Gtk.Box()
        ed.get_style_context().add_class("editor")
        self.text = Gtk.TextView()
        self.text.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
        for side in ("left", "right", "top", "bottom"):
            getattr(self.text, f"set_{side}_margin")(10)
        self.text.get_buffer().connect("changed", self._count)
        ed.pack_start(scrolled(self.text), True, True, 0)
        right.pack_start(ed, True, True, 0)
        opts = Gtk.Box(spacing=12)
        self.single = Gtk.CheckButton(label="Single line")
        self.single.connect("toggled", lambda *_: self._show_text())
        self.layout_b = Gtk.CheckButton(label="Keep spacing")
        self.layout_b.connect("toggled", lambda *_: self._show_text())
        opts.pack_start(self.single, False, False, 0)
        opts.pack_start(self.layout_b, False, False, 0)
        right.pack_start(opts, False, False, 0)
        acts = Gtk.Box(spacing=6)
        acts.pack_start(button("Copy", "edit-copy-symbolic", "accent", "pill", cb=self.copy), True, True, 0)
        acts.pack_start(button(None, "document-save-symbolic", "pill", tooltip="Save as text file",
                               cb=self.save_txt), False, False, 0)
        acts.pack_start(button(None, "x-office-document-symbolic", "pill", tooltip="Export a searchable PDF",
                               cb=self.save_pdf), False, False, 0)
        right.pack_start(acts, False, False, 0)
        panes.pack_start(right, False, False, 0)
        self.body.pack_start(panes, True, True, 0)
        self.connect("key-press-event", self._key)
        self.connect("delete-event", lambda *_: (self.fade_out(self.hide), True)[1])

    def _key(self, _w, ev):
        ctrl = ev.state & Gdk.ModifierType.CONTROL_MASK
        if ctrl and ev.keyval == Gdk.KEY_v and not self.text.has_focus():
            self.paste_image()
            return True
        if ctrl and ev.keyval == Gdk.KEY_o:
            self.open_file()
            return True
        if ctrl and ev.keyval == Gdk.KEY_w:
            self.close()
            return True
        if ev.keyval == Gdk.KEY_Escape:
            self.close()
            return True
        return False

    def present_now(self):
        if not self.get_visible():
            self.fade_in()
        self.present()

    def capture(self):
        self.hide()
        GLib.timeout_add(180, lambda: (RegionSelector(self.m.app, lambda r, pb: (self.load(pixbuf=pb), self.present_now()),
                                                      on_cancel=self.present_now,
                                                      hint="Select what to read").open(), False)[1])

    def open_file(self):
        dlg = Gtk.FileChooserNative.new("Open an image", self, Gtk.FileChooserAction.OPEN, "Open", None)
        flt = Gtk.FileFilter()
        flt.set_name("Images")
        for ext in IMAGE_TYPES:
            flt.add_pattern(f"*.{ext}")
            flt.add_pattern(f"*.{ext.upper()}")
        dlg.add_filter(flt)
        if dlg.run() == Gtk.ResponseType.ACCEPT:
            self.load(path=dlg.get_filename())

    def paste_image(self):
        cb = util.clipboard()
        pb = cb.wait_for_image()
        if pb is not None:
            self.load(pixbuf=pb)
            return
        uris = cb.wait_for_uris()
        if uris:
            self.load(path=GLib.filename_from_uri(uris[0])[0])
            return
        self.m.osd("No image on the clipboard", icon="dialog-information-symbolic", gradient="graphite")

    def load(self, path=None, pixbuf=None, result=None):
        try:
            if path:
                pixbuf = GdkPixbuf.Pixbuf.new_from_file(path)
                pixbuf = pixbuf.apply_embedded_orientation() or pixbuf
        except GLib.Error as e:
            self.m.osd("Can't open that image", str(e.message), icon="dialog-warning-symbolic", gradient="orange")
            return
        if pixbuf is None:
            return
        tmp = os.path.join(GLib.get_tmp_dir(), f"glasstoys-ocr-{os.getpid()}.png")
        pixbuf.savev(tmp, "png", [], [])
        self.image_path = tmp
        self.view.set_image(pixbuf)
        self.img_info.set_text(f"{pixbuf.get_width()} × {pixbuf.get_height()}" +
                               (f" · {os.path.basename(path)}" if path else ""))
        if result is not None:
            self._got(result, None)
        else:
            self.rerun()

    def rerun(self):
        if not self.image_path or self.busy:
            return
        self.busy = True
        self.spinner.start()
        self.title.set_text("Reading…")
        util.run_async(ocr_engine.ocr_file, self._got, self.image_path, lang=self.lang.get_active_id(),
                       psm=self.mode.get_active_id(), preprocess=self.m.s("enhance"))

    def _got(self, res, err):
        self.busy = False
        self.spinner.stop()
        self.title.set_text("Text")
        if err is not None:
            self.text.get_buffer().set_text(f"⚠ {err}")
            return
        self.result = res
        self.view.words = res.words
        self.view.queue_draw()
        self._show_text()
        c = res.confidence
        self.conf.set_text(f"{c:.0f}% confident")
        ctx = self.conf.get_style_context()
        for cls in ("green", "orange", "red"):
            ctx.remove_class(cls)
        ctx.add_class("green" if c >= 80 else "orange" if c >= 55 else "red")
        self.conf.show()

    def _show_text(self):
        if self.result is None:
            return
        self.text.get_buffer().set_text(self.result.text_layout(self.single.get_active(), self.layout_b.get_active()))

    def _count(self, buf):
        text = buf.get_text(buf.get_start_iter(), buf.get_end_iter(), False)
        self.counts.set_text(f"{len(text.split())} words · {len(text)} chars" if text else "")

    def _current(self):
        buf = self.text.get_buffer()
        return buf.get_text(buf.get_start_iter(), buf.get_end_iter(), False)

    def copy(self):
        text = self._current()
        if text:
            util.set_clipboard_text(text)
            self.m.osd("Text copied", " ".join(text.split())[:90])

    def save_txt(self):
        dlg = Gtk.FileChooserNative.new("Save text", self, Gtk.FileChooserAction.SAVE, "Save", None)
        dlg.set_current_name("recognised-text.txt")
        dlg.set_do_overwrite_confirmation(True)
        if dlg.run() == Gtk.ResponseType.ACCEPT:
            with open(dlg.get_filename(), "w") as f:
                f.write(self._current())
            self.m.osd("Saved", os.path.basename(dlg.get_filename()), icon="document-save-symbolic")

    def save_pdf(self):
        if not self.image_path:
            return
        dlg = Gtk.FileChooserNative.new("Export searchable PDF", self, Gtk.FileChooserAction.SAVE, "Export", None)
        dlg.set_current_name("scan.pdf")
        dlg.set_do_overwrite_confirmation(True)
        if dlg.run() == Gtk.ResponseType.ACCEPT:
            out = dlg.get_filename()
            util.run_async(ocr_engine.searchable_pdf, lambda r, e: self.m.osd(
                "PDF exported" if e is None else "Export failed", os.path.basename(out) if e is None else str(e),
                icon="x-office-document-symbolic"), self.image_path, out, lang=self.lang.get_active_id())


class Ocr(Module):
    id = "ocr"
    name = "OCR"
    icon = "scanner-symbolic"
    gradient = "cyan"
    summary = "Turn screenshots, photos and scans into editable text."
    description = ("A workspace for text recognition. Capture the screen, paste or drop an image, see every "
                   "recognised word on the picture, fix the text, then copy it, save it or export a "
                   "searchable PDF.")
    actions = [Action("open", "Open OCR", "<Shift><Super>o", "Open the OCR window"),
               Action("capture", "Capture into OCR", "", "Select a region and open it in OCR"),
               Action("clipboard", "OCR the clipboard image", "", "Read the text in the copied image")]

    def __init__(self, app):
        super().__init__(app)
        self.window = None

    def schema(self):
        return [Group("Recognition", [
            Choice("language", "Language", "auto", options=language_options()),
            Choice("mode", "Text layout", "auto", options=[
                ("auto", "Automatic"), ("block", "Single block"), ("column", "Single column"),
                ("line", "Single line"), ("sparse", "Scattered text")]),
            Switch("enhance", "Enhance image", True, "Enlarge small text and fix light-on-dark text first."),
        ])]

    def check(self):
        return [] if ocr_engine.available() else [
            "Tesseract isn't installed. Install it with: sudo apt install tesseract-ocr"]

    def win(self):
        if self.window is None:
            self.window = OcrWindow(self)
            self.window.connect("destroy", lambda *_: setattr(self, "window", None))
        return self.window

    def stop(self):
        if self.window is not None:
            self.window.destroy()

    def do_open(self, value=None, **_):
        w = self.win()
        w.present_now()
        if value and os.path.isfile(os.path.expanduser(value)):
            w.load(path=os.path.expanduser(value))
        return True

    def do_capture(self, **_):
        w = self.win()
        RegionSelector(self.app, lambda r, pb: (w.load(pixbuf=pb), w.present_now()),
                       hint="Select what to read").open()
        return True

    def do_clipboard(self, **_):
        w = self.win()
        w.present_now()
        w.paste_image()
        return True

    def open_with(self, pixbuf, result):
        w = self.win()
        w.load(pixbuf=pixbuf, result=result)
        w.present_now()
