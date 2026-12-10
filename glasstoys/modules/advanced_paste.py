"""Advanced Paste: paste the clipboard as plain text, Markdown, JSON, a file, recognised text and more."""

import datetime
import json
import mimetypes
import os
import re
import shutil
import subprocess
import threading
import time

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, GdkPixbuf, GLib, Gtk

from .. import capture, glass, ocr_engine, transforms, util, wm
from ..config import CACHE_DIR
from ..glass import AppIcon, button, label, scrolled
from .base import Action, Choice, Group, Info, Lines, Module, Switch

OUT_DIR = os.path.join(CACHE_DIR, "paste")
CLIPSHELF_HISTORY = os.path.expanduser("~/.local/share/clipshelf/history.json")
AUDIO_VIDEO = ("audio/", "video/")


class Clip:
    """A snapshot of what is on the clipboard."""

    def __init__(self, text=None, html=None, pixbuf=None, files=None, source="clipboard"):
        self.text, self.html, self.pixbuf, self.files, self.source = text, html, pixbuf, files or [], source

    @property
    def kind(self):
        if self.files:
            return "files"
        if self.pixbuf is not None:
            return "image"
        if self.html:
            return "html"
        if self.text:
            return "text"
        return "empty"

    def label(self):
        return {"files": f"{len(self.files)} file{'s' if len(self.files) != 1 else ''}", "image": "Image",
                "html": "Rich text", "text": "Text", "empty": "Empty"}[self.kind]


def _decode_html(raw):
    if raw.startswith(b"\xff\xfe") or raw.startswith(b"\xfe\xff"):
        return raw.decode("utf-16")
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode("latin-1")


def read_clipboard(primary=False):
    cb = util.clipboard(primary)
    ok, targets = cb.wait_for_targets()
    names = [t.name() for t in targets] if ok and targets else []
    clip = Clip(source="selection" if primary else "clipboard")
    if "x-special/gnome-copied-files" in names or "text/uri-list" in names:
        uris = cb.wait_for_uris() or []
        clip.files = [p for p in (GLib.filename_from_uri(u)[0] if u.startswith("file:") else None for u in uris) if p]
        if clip.files:
            return clip
    if any(n.startswith("image/") for n in names) and not any(n in names for n in ("text/html",)):
        clip.pixbuf = cb.wait_for_image()
        if clip.pixbuf is not None:
            return clip
    if "text/html" in names:
        sel = cb.wait_for_contents(Gdk.Atom.intern("text/html", False))
        if sel is not None and sel.get_data():
            clip.html = _decode_html(bytes(sel.get_data()))
    clip.text = cb.wait_for_text()
    if not clip.text and clip.html:
        clip.text = transforms.html_to_text(clip.html)
    if not clip.text and clip.html is None and any(n.startswith("image/") for n in names):
        clip.pixbuf = cb.wait_for_image()
    return clip


def _stamp():
    return datetime.datetime.now().strftime("%Y-%m-%d %H.%M.%S")


def _out(name):
    os.makedirs(OUT_DIR, exist_ok=True)
    return os.path.join(OUT_DIR, name)


def _mime(path):
    return mimetypes.guess_type(path)[0] or ""


class Transcoder:
    def __init__(self, src, kind, progress):
        self.src, self.kind, self.progress = src, kind, progress
        self.proc = None
        self.cancelled = False

    def run(self):
        if not shutil.which("ffmpeg"):
            raise RuntimeError("FFmpeg isn't installed (sudo apt install ffmpeg)")
        base = os.path.splitext(os.path.basename(self.src))[0]
        out = _out(f"{base}.{self.kind}")
        if os.path.abspath(out) == os.path.abspath(self.src):
            out = _out(f"{base} (converted).{self.kind}")
        dur = 0.0
        if shutil.which("ffprobe"):
            p = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0",
                                self.src], capture_output=True, text=True)
            try:
                dur = float(p.stdout.strip())
            except ValueError:
                dur = 0.0
        if self.kind == "mp3":
            codec = ["-vn", "-c:a", "libmp3lame", "-q:a", "2", "-map_metadata", "0"]
        else:
            codec = ["-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p",
                     "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", "-map_metadata", "0"]
        cmd = ["ffmpeg", "-y", "-nostdin", "-i", self.src] + codec + ["-progress", "pipe:1", "-nostats", out]
        self.proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        err_lines = []
        threading.Thread(target=lambda: err_lines.extend(self.proc.stderr), daemon=True).start()
        for ln in self.proc.stdout:
            if ln.startswith("out_time_us=") or ln.startswith("out_time_ms="):
                try:
                    t = int(ln.split("=")[1]) / 1e6
                    if dur:
                        GLib.idle_add(self.progress, min(1.0, t / dur))
                except ValueError:
                    pass
        self.proc.wait()
        if self.cancelled:
            raise RuntimeError("Cancelled")
        if self.proc.returncode != 0:
            msg = [l.strip() for l in err_lines if l.strip()]
            raise RuntimeError(msg[-1] if msg else "FFmpeg failed")
        return out

    def cancel(self):
        self.cancelled = True
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()


class PastePopup(glass.GlassWindow):
    def __init__(self, module):
        super().__init__(kind="popup", radius=24, shadow=30, header=False)
        self.m = module
        self.set_wmclass("glasstoys-paste", "GlassToys")
        self.set_title("Advanced Paste")
        self.set_keep_above(True)
        self.set_skip_taskbar_hint(True)
        self.set_skip_pager_hint(True)
        self.set_type_hint(Gdk.WindowTypeHint.DIALOG)
        self.set_resizable(False)
        self.clip = Clip()
        self.target = None
        self.busy = None
        self.history_mode = False
        self._had_focus = False

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        box.set_margin_start(14)
        box.set_margin_end(14)
        box.set_margin_top(14)
        box.set_margin_bottom(12)
        head = Gtk.Box(spacing=10)
        head.pack_start(AppIcon(module.icon, module.gradient, 30), False, False, 0)
        head.pack_start(label("Advanced Paste", "title-3"), False, False, 0)
        self.kind = label("", "badge")
        self.kind.set_valign(Gtk.Align.CENTER)
        head.pack_start(self.kind, False, False, 0)
        self.hist_btn = Gtk.ToggleButton()
        self.hist_btn.add(glass.icon_image("document-open-recent-symbolic", 16))
        self.hist_btn.get_style_context().add_class("flat")
        self.hist_btn.get_style_context().add_class("circular")
        self.hist_btn.set_tooltip_text("Clipboard history (from clipshelf)")
        self.hist_btn.connect("toggled", lambda b: self.set_history_mode(b.get_active()))
        head.pack_end(button(None, "emblem-system-symbolic", "flat", "circular", "dim", tooltip="Settings",
                             cb=lambda: (self.close_popup(), self.m.app.show_settings(self.m.id))), False, False, 0)
        head.pack_end(self.hist_btn, False, False, 0)
        box.pack_start(head, False, False, 0)

        self.preview = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.preview.get_style_context().add_class("card")
        self.preview.get_style_context().add_class("inset")
        box.pack_start(self.preview, False, False, 0)

        self.search = Gtk.SearchEntry(placeholder_text="Filter actions")
        self.search.get_style_context().add_class("search")
        self.search.connect("search-changed", lambda *_: self.rebuild())
        self.search.connect("key-press-event", self._search_key)
        box.pack_start(self.search, False, False, 0)

        self.list = Gtk.ListBox()
        self.list.set_selection_mode(Gtk.SelectionMode.BROWSE)
        self.list.connect("row-activated", lambda _l, r: self.run(r))
        self.list.connect("row-selected", lambda _l, r: self._selected(r))
        self.list.set_header_func(self._header)
        self.scroller = scrolled(self.list)
        self.scroller.set_size_request(-1, 300)
        box.pack_start(self.scroller, True, True, 0)

        self.result = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        self.result.get_style_context().add_class("card")
        self.result.get_style_context().add_class("inset")
        self.result.set_no_show_all(True)
        box.pack_start(self.result, False, False, 0)

        self.progress = Gtk.Box(spacing=10)
        self.progress.set_no_show_all(True)
        self.pbar = Gtk.ProgressBar()
        self.pbar.set_valign(Gtk.Align.CENTER)
        self.plabel = label("", "caption", "dim")
        self.progress.pack_start(self.plabel, False, False, 0)
        self.progress.pack_start(self.pbar, True, True, 0)
        self.progress.pack_end(button("Cancel", None, "small", cb=self.cancel_busy), False, False, 0)
        box.pack_start(self.progress, False, False, 0)

        hints = Gtk.Box(spacing=12)
        hints.set_halign(Gtk.Align.CENTER)
        for keys, text in ((["Enter"], "paste"), (["Shift", "Enter"], "copy only"), (["Ctrl", "1–9"], "quick"),
                           (["Esc"], "close")):
            hb = Gtk.Box(spacing=3)
            for k in keys:
                hb.pack_start(glass.kbd(k), False, False, 0)
            hb.pack_start(label(text, "faint", "small"), False, False, 2)
            hints.pack_start(hb, False, False, 0)
        box.pack_start(hints, False, False, 0)
        self.add(box)
        self.set_glass_size(460, 560)
        self.connect("key-press-event", self._key)
        self.connect("focus-in-event", lambda *_: setattr(self, "_had_focus", True))
        self.connect("focus-out-event", self._focus_out)
        self.connect("delete-event", lambda *_: (self.close_popup(), True)[1])

    # ── open/close ──
    def open(self, clip, target):
        self.clip, self.target = clip, target
        self.history_mode = False
        self.hist_btn.set_active(False)
        self.hist_btn.set_visible(self.m.s("history") and os.path.exists(CLIPSHELF_HISTORY))
        self.search.set_text("")
        self._fill_preview()
        self.rebuild()
        self.outer.show_all()
        self.hist_btn.set_visible(self.m.s("history") and os.path.exists(CLIPSHELF_HISTORY))
        _m, nat = self.get_preferred_size()
        gw, gh = nat.width - 2 * self.margin, nat.height - 2 * self.margin
        if self.m.s("position") == "pointer":
            px, py = capture.pointer_position()
            mon = capture.monitor_at(px, py)
            wa = mon["workarea"]
            x = min(max(wa.x + 8, px - gw // 2), wa.x + wa.width - gw - 8)
            y = min(max(wa.y + 8, py + 16), wa.y + wa.height - gh - 8)
        else:
            mon = capture.monitor_at_pointer()
            wa = mon["workarea"]
            x, y = wa.x + (wa.width - gw) // 2, wa.y + (wa.height - gh) // 3
        self.capture_backdrop_around(x, y, gw, gh)
        self.move_glass(x, y)
        self._had_focus = False
        self.fade_in(dy=8, duration=200)
        glass.present_focused(self, self.m.app.startup_id)
        self.search.grab_focus()

    def close_popup(self, done=None):
        if self.busy is not None:
            self.cancel_busy()
        self.fade_out(done, duration=110)

    def _focus_out(self, *_):
        if self._had_focus and self.m.s("close_on_blur") and self.busy is None:
            GLib.timeout_add(80, lambda: (not self.is_active() and self.get_visible() and self.close_popup(), False)[1])
        return False

    # ── preview ──
    def _fill_preview(self):
        for ch in self.preview.get_children():
            self.preview.remove(ch)
        c = self.clip
        self.kind.set_text(c.label() + (" · selection" if c.source == "selection" else ""))
        self.preview.set_visible(self.m.s("show_preview") and c.kind != "empty")
        if not self.m.s("show_preview"):
            return
        inner = Gtk.Box(spacing=10)
        inner.set_margin_start(12)
        inner.set_margin_end(12)
        inner.set_margin_top(10)
        inner.set_margin_bottom(10)
        if c.kind == "image":
            pb = c.pixbuf
            k = min(400 / pb.get_width(), 110 / pb.get_height(), 1.0)
            img = Gtk.Image.new_from_pixbuf(pb.scale_simple(max(1, int(pb.get_width() * k)),
                                                            max(1, int(pb.get_height() * k)),
                                                            GdkPixbuf.InterpType.BILINEAR))
            inner.pack_start(img, False, False, 0)
            inner.pack_start(label(f"{pb.get_width()} × {pb.get_height()}", "dim", "caption"), False, False, 0)
        elif c.kind == "files":
            col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
            for p in c.files[:4]:
                row = Gtk.Box(spacing=6)
                row.pack_start(glass.icon_image("text-x-generic-symbolic" if os.path.isfile(p) else "folder-symbolic", 14),
                               False, False, 0)
                row.pack_start(label(os.path.basename(p) or p, ellipsize=True), True, True, 0)
                col.pack_start(row, False, False, 0)
            if len(c.files) > 4:
                col.pack_start(label(f"and {len(c.files) - 4} more", "faint", "small"), False, False, 0)
            inner.pack_start(col, True, True, 0)
        else:
            text = c.text or ""
            lines = text.splitlines()
            shown = "\n".join(ln[:160] for ln in lines[:5]) + ("\n…" if len(lines) > 5 else "")
            lb = label(shown, "mono", "caption", wrap=True)
            lb.set_max_width_chars(60)
            inner.pack_start(lb, True, True, 0)
            stats = label(f"{len(text.split())} words\n{len(text)} chars", "faint", "small")
            stats.set_valign(Gtk.Align.START)
            stats.set_justify(Gtk.Justification.RIGHT)
            inner.pack_end(stats, False, False, 0)
        self.preview.pack_start(inner, False, False, 0)
        self.preview.show_all()

    # ── actions ──
    def rebuild(self):
        for ch in self.list.get_children():
            self.list.remove(ch)
        q = self.search.get_text().strip().lower()
        if self.history_mode:
            entries = self.m.history_entries()
            for e in entries:
                if q and q not in e.lower():
                    continue
                self._add_row(("history", e), e.replace("\n", " ⏎ ")[:80], "edit-paste-symbolic", "Clipboard history")
            if not entries:
                self._add_empty("No clipboard history yet")
        else:
            acts = self.m.actions_for(self.clip)
            for a in acts:
                if q and q not in a["label"].lower() and q not in a["group"].lower():
                    continue
                self._add_row(a, a["label"], a["icon"], a["group"])
            if not acts:
                self._add_empty("The clipboard is empty. Copy something first.")
        self._number_rows()
        self.list.show_all()
        first = self.list.get_row_at_index(0)
        if first is not None and getattr(first, "payload", None) is not None:
            self.list.select_row(first)

    def _add_empty(self, text):
        r = Gtk.ListBoxRow()
        r.payload = None
        r.set_selectable(False)
        r.set_activatable(False)
        lb = label(text, "dim", xalign=0.5)
        lb.set_margin_top(30)
        lb.set_margin_bottom(30)
        r.add(lb)
        self.list.add(r)

    def _add_row(self, payload, text, icon, group):
        r = Gtk.ListBoxRow()
        r.get_style_context().add_class("result")
        r.payload, r.group = payload, group
        b = Gtk.Box(spacing=10)
        b.pack_start(glass.icon_image(icon, 16, "dim"), False, False, 0)
        b.pack_start(label(text, ellipsize=True), True, True, 0)
        r.hint = Gtk.Box(spacing=2)
        b.pack_end(r.hint, False, False, 0)
        r.add(b)
        self.list.add(r)

    def _number_rows(self):
        i = 0
        for r in self.list.get_children():
            if getattr(r, "payload", None) is None:
                continue
            for ch in r.hint.get_children():
                r.hint.remove(ch)
            if i < 9:
                r.hint.pack_start(glass.kbd(f"Ctrl {i + 1}"), False, False, 0)
            i += 1

    def _header(self, row, before):
        g = getattr(row, "group", None)
        if g and (before is None or getattr(before, "group", None) != g):
            h = label(g.upper(), "section")
            h.set_margin_start(14)
            h.set_margin_top(8 if before is not None else 2)
            h.set_margin_bottom(2)
            row.set_header(h)
        else:
            row.set_header(None)

    def set_history_mode(self, on):
        self.history_mode = on
        self.search.set_placeholder_text("Search history" if on else "Filter actions")
        self.rebuild()

    def _selected(self, row):
        for ch in self.result.get_children():
            self.result.remove(ch)
        self.result.hide()
        if row is None or not self.m.s("preview_result") or self.history_mode:
            return
        a = getattr(row, "payload", None)
        if not a or a.get("kind") != "text" or not a.get("fast"):
            return
        try:
            out = a["fn"](self.clip)
        except Exception as e:
            out = f"⚠ {e}"
        if not isinstance(out, str):
            return
        lines = out.splitlines()
        shown = "\n".join(ln[:140] for ln in lines[:6]) + ("\n…" if len(lines) > 6 else "")
        t = label("RESULT", "section")
        t.set_margin_start(12)
        t.set_margin_top(8)
        lb = label(shown or "(empty)", "mono", "caption", wrap=True)
        lb.set_margin_start(12)
        lb.set_margin_end(12)
        lb.set_margin_bottom(10)
        lb.set_max_width_chars(60)
        self.result.pack_start(t, False, False, 0)
        self.result.pack_start(lb, False, False, 0)
        for ch in self.result.get_children():
            ch.show_all()
        self.result.show()

    def _search_key(self, _w, ev):
        if ev.keyval in (Gdk.KEY_Down, Gdk.KEY_Up):
            self._move(1 if ev.keyval == Gdk.KEY_Down else -1)
            return True
        return False

    def _move(self, d):
        rows = [r for r in self.list.get_children() if getattr(r, "payload", None) is not None and r.get_mapped()]
        if not rows:
            return
        cur = self.list.get_selected_row()
        i = rows.index(cur) if cur in rows else -1
        r = rows[max(0, min(len(rows) - 1, i + d))]
        self.list.select_row(r)
        adj = self.scroller.get_vadjustment()
        a = r.get_allocation()
        if a.y < adj.get_value():
            adj.set_value(a.y)
        elif a.y + a.height > adj.get_value() + adj.get_page_size():
            adj.set_value(a.y + a.height - adj.get_page_size())

    def _key(self, _w, ev):
        k = ev.keyval
        ctrl = ev.state & Gdk.ModifierType.CONTROL_MASK
        shift = ev.state & Gdk.ModifierType.SHIFT_MASK
        if k == Gdk.KEY_Escape:
            if self.busy is not None:
                self.cancel_busy()
            elif self.search.get_text():
                self.search.set_text("")
            else:
                self.close_popup()
            return True
        if k in (Gdk.KEY_Return, Gdk.KEY_KP_Enter):
            r = self.list.get_selected_row()
            if r is not None:
                self.run(r, paste=not shift)
            return True
        if ctrl and Gdk.KEY_1 <= k <= Gdk.KEY_9:
            rows = [r for r in self.list.get_children() if getattr(r, "payload", None) is not None]
            i = k - Gdk.KEY_1
            if i < len(rows):
                self.run(rows[i], paste=not shift)
            return True
        if ctrl and k == Gdk.KEY_h and self.hist_btn.get_visible():
            self.hist_btn.set_active(not self.hist_btn.get_active())
            return True
        return False

    def run(self, row, paste=True):
        p = getattr(row, "payload", None)
        if p is None or self.busy is not None:
            return
        if isinstance(p, tuple) and p[0] == "history":
            self.clip = Clip(text=p[1], source="history")
            self.hist_btn.set_active(False)
            self._fill_preview()
            self.rebuild()
            return
        self.m.execute(p, self.clip, self.target, paste=paste, popup=self)

    def start_busy(self, text, cancel):
        self.busy = cancel or True
        self.plabel.set_text(text)
        self.pbar.set_fraction(0)
        for ch in self.progress.get_children():
            ch.show_all()
        self.progress.show()
        self.list.set_sensitive(False)

    def set_progress(self, frac):
        if frac is None:
            self.pbar.pulse()
        else:
            self.pbar.set_fraction(frac)
        return False

    def end_busy(self):
        self.busy = None
        self.progress.hide()
        self.list.set_sensitive(True)

    def cancel_busy(self):
        if self.busy is not None:
            cb, self.busy = self.busy, None
            if callable(cb):
                cb()
        self.end_busy()


class AdvancedPaste(Module):
    id = "advanced_paste"
    name = "Advanced Paste"
    icon = "edit-paste-symbolic"
    gradient = "blue"
    summary = "Paste as plain text, Markdown, JSON, a file, recognised text, or reformatted."
    description = ("Open a menu of ways to paste what you copied: strip formatting, turn web pages into "
                   "Markdown, turn CSV, XML, YAML or INI into JSON, save it as a file, read text out of an "
                   "image, convert audio and video, change case, encode, or run your own commands.")
    actions = [Action("open", "Open Advanced Paste", "<Shift><Super>v"),
               Action("plain", "Paste as plain text", "<Control><Alt><Super>v", launcher=False),
               Action("markdown", "Paste as Markdown", "", launcher=False),
               Action("json", "Paste as JSON", "", launcher=False),
               Action("ocr", "Paste the text in a copied image", "", launcher=False)]

    def __init__(self, app):
        super().__init__(app)
        self.popup = None

    def schema(self):
        return [
            Group("Window", [
                Switch("show_preview", "Show what's on the clipboard", True),
                Switch("preview_result", "Preview the result", True, "See what an action will paste before "
                       "you choose it."),
                Choice("position", "Open", "pointer", style="segmented",
                       options=[("pointer", "At the pointer"), ("center", "Centred")]),
                Switch("close_on_blur", "Close when it loses focus", True),
                Switch("history", "Offer clipboard history", True, "Shows recent items from clipshelf, if you use it."),
            ]),
            Group("Pasting", [
                Switch("use_selection", "Use selected text", False, "Work on the text you've highlighted (the "
                       "X11 primary selection) when there is some, instead of the clipboard."),
                Switch("restore_clipboard", "Restore the clipboard afterwards", False, "Put the original "
                       "clipboard back after pasting the transformed version."),
            ]),
            Group("Custom actions", [
                Lines("custom_actions", "Your actions", ["Sort JSON keys = python3 -c \"import json,sys;print(json.dumps(json.load(sys.stdin),indent=2,sort_keys=True))\"",
                                                         "Reverse lines = tac"],
                      "One per line as “Name = shell command”. The command gets the clipboard text on stdin and "
                      "its output is pasted.", height=80),
            ]),
            Group("Actions", [Info("Untick actions you never use to keep the menu short.")]),
        ]

    def extra_defaults(self):
        return {"hidden": []}

    def extra_page(self):
        grid = Gtk.FlowBox()
        grid.set_selection_mode(Gtk.SelectionMode.NONE)
        grid.set_max_children_per_line(3)
        grid.set_min_children_per_line(2)
        for side in ("start", "end", "top", "bottom"):
            getattr(grid, f"set_margin_{side}")(12)
        hidden = set(self.s("hidden"))
        for aid, (lab, _i, _g, _f) in transforms.TEXT_TRANSFORMS.items():
            cb = Gtk.CheckButton(label=lab)
            cb.set_active(aid not in hidden)

            def toggled(c, aid=aid):
                cur = set(self.s("hidden"))
                cur.discard(aid) if c.get_active() else cur.add(aid)
                self.set("hidden", sorted(cur))
            cb.connect("toggled", toggled)
            grid.add(cb)
        return glass.card(grid)

    def check(self):
        issues = []
        if not shutil.which("ffmpeg"):
            issues.append("FFmpeg isn't installed, so audio/video transcoding is unavailable.")
        if not ocr_engine.available():
            issues.append("Tesseract isn't installed, so “Image to text” is unavailable.")
        return issues

    def stop(self):
        if self.popup is not None:
            self.popup.destroy()
            self.popup = None

    # ── sources ──
    def current_clip(self):
        if self.s("use_selection"):
            sel = read_clipboard(primary=True)
            if sel.text and sel.text.strip():
                return sel
        return read_clipboard()

    def history_entries(self):
        try:
            with open(CLIPSHELF_HISTORY) as f:
                items = json.load(f).get("items", [])
        except (OSError, ValueError):
            return []
        items = [i for i in items if i.get("kind") == "text" and i.get("text")]
        items.sort(key=lambda i: float(i.get("time") or 0), reverse=True)
        return [i["text"] for i in items[:50]]

    # ── what can be done with a clip ──
    def actions_for(self, clip):
        k = clip.kind
        hidden = set(self.s("hidden"))
        out = []

        def text_fn(aid):
            return lambda c: transforms.apply_text(aid, c.text or "", c.html if aid == "markdown" else None)

        if k in ("text", "html"):
            for aid, (lab, icon, group, _fn) in transforms.TEXT_TRANSFORMS.items():
                if aid in hidden:
                    continue
                if aid == "plain-text" and k == "text":
                    lab = "Paste as plain text"
                out.append(dict(id=aid, label=lab, icon=icon, group=group, kind="text", fast=True, fn=text_fn(aid)))
            for name, cmd in self.custom_actions():
                out.append(dict(id="custom:" + name, label=name, icon="utilities-terminal-symbolic", group="Custom",
                                kind="text", fast=False, fn=lambda c, cmd=cmd: transforms.run_command(cmd, c.text or "")))
            out.append(dict(id="txt-file", label="Paste as .txt file", icon="text-x-generic-symbolic", group="Files",
                            kind="file", fn=lambda c: self._write(f"Pasted text {_stamp()}.txt", c.text or "")))
            out.append(dict(id="md-file", label="Paste as .md file", icon="text-x-generic-symbolic", group="Files",
                            kind="file", fn=lambda c: self._write(f"Pasted text {_stamp()}.md",
                                                                  transforms.apply_text("markdown", c.text or "", c.html))))
            out.append(dict(id="html-file", label="Paste as .html file", icon="text-html-symbolic", group="Files",
                            kind="file", fn=lambda c: self._write(f"Pasted page {_stamp()}.html", self._html_doc(c))))
        elif k == "image":
            out.append(dict(id="ocr", label="Image to text", icon="insert-text-symbolic", group="Image", kind="text",
                            fast=False, slow="Reading text…", fn=lambda c: ocr_engine.ocr_pixbuf(c.pixbuf).text))
            out.append(dict(id="png-file", label="Paste as .png file", icon="image-x-generic-symbolic", group="Files",
                            kind="file", fn=lambda c: self._save_img(c.pixbuf, "png")))
            out.append(dict(id="jpg-file", label="Paste as .jpg file", icon="image-x-generic-symbolic", group="Files",
                            kind="file", fn=lambda c: self._save_img(c.pixbuf, "jpeg")))
        elif k == "files":
            files = clip.files
            out.append(dict(id="paths", label="Paste file paths as text", icon="folder-symbolic", group="Files",
                            kind="text", fast=True, fn=lambda c: "\n".join(c.files)))
            out.append(dict(id="names", label="Paste file names as text", icon="folder-symbolic", group="Files",
                            kind="text", fast=True, fn=lambda c: "\n".join(os.path.basename(p) for p in c.files)))
            if len(files) == 1 and os.path.isfile(files[0]):
                f = files[0]
                mime = _mime(f)
                if mime.startswith("image/"):
                    out.insert(0, dict(id="ocr", label="Image to text", icon="insert-text-symbolic", group="Image",
                                       kind="text", fast=False, slow="Reading text…",
                                       fn=lambda c: ocr_engine.ocr_file(c.files[0]).text))
                if mime.startswith(AUDIO_VIDEO):
                    out.insert(0, dict(id="mp3", label="Transcode to .mp3", icon="audio-x-generic-symbolic",
                                       group="Transcode", kind="transcode", target="mp3"))
                    if mime.startswith("video/"):
                        out.insert(1, dict(id="mp4", label="Transcode to .mp4 (H.264/AAC)", icon="video-x-generic-symbolic",
                                           group="Transcode", kind="transcode", target="mp4"))
                if (mime.startswith("text/") or mime in ("application/json", "application/xml")) and \
                        os.path.getsize(f) < 2_000_000:
                    out.append(dict(id="contents", label="Paste the file's contents", icon="text-x-generic-symbolic",
                                    group="Files", kind="text", fast=False, fn=lambda c: open(c.files[0], errors="replace").read()))
        return out

    def custom_actions(self):
        out = []
        for ln in self.s("custom_actions") or []:
            if "=" in ln:
                name, cmd = ln.split("=", 1)
                if name.strip() and cmd.strip():
                    out.append((name.strip(), cmd.strip()))
        return out

    @staticmethod
    def _html_doc(c):
        if c.html:
            return c.html if "<html" in c.html.lower() else f"<!doctype html>\n<meta charset=utf-8>\n{c.html}\n"
        import html as h
        return f"<!doctype html>\n<meta charset=utf-8>\n<pre>{h.escape(c.text or '')}</pre>\n"

    @staticmethod
    def _write(name, text):
        p = _out(name)
        with open(p, "w") as f:
            f.write(text)
        return [p]

    @staticmethod
    def _save_img(pb, fmt):
        ext = "jpg" if fmt == "jpeg" else fmt
        p = _out(f"Pasted image {_stamp()}.{ext}")
        if fmt == "jpeg" and pb.get_has_alpha():
            pb = pb.composite_color_simple(pb.get_width(), pb.get_height(), GdkPixbuf.InterpType.NEAREST, 255, 8,
                                           0xFFFFFF, 0xFFFFFF)
        pb.savev(p, fmt, ["quality"] if fmt == "jpeg" else [], ["92"] if fmt == "jpeg" else [])
        return [p]

    # ── running ──
    def execute(self, a, clip, target, paste=True, popup=None):
        kind = a["kind"]
        if kind == "transcode":
            if popup is None:
                return
            t = Transcoder(clip.files[0], a["target"], popup.set_progress)
            popup.start_busy(f"Converting to .{a['target']}…", t.cancel)
            util.run_async(t.run, lambda out, err: self._after_slow(popup, ("files", [out]) if err is None else None,
                                                                    err, target, paste, clip))
            return
        if kind == "file" or a.get("slow") or not a.get("fast", True):
            if popup is not None:
                popup.start_busy(a.get("slow") or "Working…", None)
                GLib.timeout_add(80, lambda: (popup.set_progress(None), popup.busy is not None)[1])
            result_kind = "files" if kind == "file" else "text"
            util.run_async(a["fn"], lambda out, err: self._after_slow(popup, (result_kind, out) if err is None else None,
                                                                      err, target, paste, clip), clip)
            return
        try:
            out = a["fn"](clip)
        except Exception as e:
            self.osd("Couldn't do that", str(e), icon="dialog-warning-symbolic", gradient="orange")
            return
        self.deliver(("text", out), target, paste, popup, clip)

    def _after_slow(self, popup, result, err, target, paste, clip):
        if popup is not None:
            popup.end_busy()
        if err is not None:
            if str(err) != "Cancelled":
                self.osd("Couldn't do that", str(err)[:140], icon="dialog-warning-symbolic", gradient="orange")
            return
        if result[0] == "text" and not (result[1] or "").strip():
            self.osd("Nothing to paste", "The result was empty", icon="dialog-information-symbolic", gradient="graphite")
            return
        self.deliver(result, target, paste, popup, clip)

    def deliver(self, result, target, paste, popup, original=None):
        kind, payload = result
        if kind == "text":
            util.set_clipboard_text(payload)
        elif kind == "files":
            util.set_clipboard_files(payload)
        elif kind == "image":
            util.set_clipboard_image(payload)

        def after():
            if not paste:
                what = {"text": "Copied the result", "files": "Copied as a file"}.get(kind, "Copied")
                self.osd(what, os.path.basename(payload[0]) if kind == "files" else " ".join(payload.split())[:80])
                return
            self.paste_into(target)
            if self.s("restore_clipboard") and original is not None:
                GLib.timeout_add(700, lambda: (self._restore(original), False)[1])
        if popup is not None and popup.get_visible():
            popup.close_popup(after)
        else:
            after()

    def paste_into(self, target):
        x11 = self.app.x11
        if target is not None:
            try:
                wm.activate(target)
            except Exception:
                pass
        xid = target.get_xid() if target is not None else None

        def wait(start=time.monotonic()):
            if x11.modifiers_down() and time.monotonic() - start < 1.2:
                return True
            x11.paste(xid)
            return False
        GLib.timeout_add(90, lambda: GLib.timeout_add(15, wait) and False)

    def _restore(self, clip):
        if clip.files:
            util.set_clipboard_files(clip.files)
        elif clip.pixbuf is not None:
            util.set_clipboard_image(clip.pixbuf)
        elif clip.text is not None:
            util.set_clipboard_text(clip.text)

    # ── shortcuts ──
    def do_open(self, **_):
        target = wm.active_window()
        if target is not None and target.get_pid() == os.getpid():
            target = None
        clip = self.current_clip()
        if self.popup is None:
            self.popup = PastePopup(self)
        elif self.popup.get_visible():
            self.popup.close_popup()
            return True
        self.popup.open(clip, target)
        return True

    def _direct(self, aid):
        target = wm.active_window()
        clip = self.current_clip()
        acts = {a["id"]: a for a in self.actions_for(clip)}
        if aid not in acts:
            names = {"plain-text": "plain text", "markdown": "Markdown", "json": "JSON", "ocr": "text"}
            self.osd(f"Can't paste this as {names.get(aid, aid)}", f"The clipboard holds {clip.label().lower()}",
                     icon="dialog-information-symbolic", gradient="graphite")
            return False
        self.execute(acts[aid], clip, target, paste=True)
        return True

    def do_plain(self, **_):
        return self._direct("plain-text")

    def do_markdown(self, **_):
        return self._direct("markdown")

    def do_json(self, **_):
        return self._direct("json")

    def do_ocr(self, **_):
        return self._direct("ocr")

    def status(self):
        return None
