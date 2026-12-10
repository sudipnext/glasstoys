"""Command Palette: a Spotlight-style launcher for apps, files, windows, maths, commands and more."""

import datetime
import os
import re
import shlex
import shutil
import signal
import subprocess
import threading
import time
import urllib.parse
import xml.etree.ElementTree as ET

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, GdkPixbuf, Gio, GLib, Gtk

from .. import calc, capture, glass, util, wm
from ..config import DATA_DIR, atomic_write_json, load_json
from ..glass import label, scrolled
from .base import Action, Choice, Group, Info, Lines, Module, Number, Switch

STATE_FILE = os.path.join(DATA_DIR, "launcher.json")
ROW_H = 54

SETTINGS_PANELS = [
    ("wifi", "Wi-Fi", "network-wireless-symbolic"), ("network", "Network", "network-wired-symbolic"),
    ("bluetooth", "Bluetooth", "bluetooth-symbolic"), ("display", "Displays", "video-display-symbolic"),
    ("sound", "Sound", "audio-speakers-symbolic"), ("power", "Power", "battery-symbolic"),
    ("background", "Appearance & Background", "preferences-desktop-wallpaper-symbolic"),
    ("ubuntu", "Ubuntu Desktop", "preferences-desktop-appearance-symbolic"),
    ("notifications", "Notifications", "preferences-system-notifications-symbolic"),
    ("search", "Search", "system-search-symbolic"), ("multitasking", "Multitasking", "view-grid-symbolic"),
    ("applications", "Apps", "preferences-desktop-apps-symbolic"), ("privacy", "Privacy", "preferences-system-privacy-symbolic"),
    ("online-accounts", "Online Accounts", "goa-panel-symbolic"), ("sharing", "Sharing", "preferences-system-sharing-symbolic"),
    ("mouse", "Mouse & Touchpad", "input-mouse-symbolic"), ("keyboard", "Keyboard & Shortcuts", "input-keyboard-symbolic"),
    ("printers", "Printers", "printer-symbolic"), ("removable-media", "Removable Media", "media-removable-symbolic"),
    ("color", "Colour", "preferences-color-symbolic"), ("region", "Region & Language", "preferences-desktop-locale-symbolic"),
    ("universal-access", "Accessibility", "preferences-desktop-accessibility-symbolic"), ("users", "Users", "system-users-symbolic"),
    ("default-apps", "Default Apps", "starred-symbolic"), ("datetime", "Date & Time", "preferences-system-time-symbolic"),
    ("info-overview", "About this computer", "help-about-symbolic"), ("wacom", "Wacom Tablet", "input-tablet-symbolic"),
]

ENGINES = {"duckduckgo": ("DuckDuckGo", "https://duckduckgo.com/?q={q}"),
           "google": ("Google", "https://www.google.com/search?q={q}"),
           "bing": ("Bing", "https://www.bing.com/search?q={q}"),
           "brave": ("Brave", "https://search.brave.com/search?q={q}"),
           "startpage": ("Startpage", "https://www.startpage.com/do/search?q={q}"),
           "ecosia": ("Ecosia", "https://www.ecosia.org/search?q={q}")}


def fuzzy(q, s):
    """Score how well query q matches string s (0 = no match)."""
    if not q:
        return 1
    s = s.lower()
    if s == q:
        return 120
    if s.startswith(q):
        return 100 - min(20, len(s) - len(q)) * 0.5
    words = re.split(r"[\s\-_./]+", s)
    if any(w.startswith(q) for w in words):
        return 85
    initials = "".join(w[0] for w in words if w)
    if len(q) >= 2 and initials.startswith(q):
        return 80
    if q in s:
        return 70 - s.index(q) * 0.3
    # subsequence
    pos, gaps, last = 0, 0, -1
    for ch in q:
        i = s.find(ch, pos)
        if i < 0:
            return 0
        if last >= 0:
            gaps += i - last - 1
        last, pos = i, i + 1
    return max(1, 45 - gaps * 2)


class Result:
    __slots__ = ("key", "title", "subtitle", "icon", "score", "run", "actions", "kind", "copy", "gicon", "pixbuf",
                 "keep_open", "pinnable", "gradient")

    def __init__(self, key, title, subtitle="", icon="application-x-executable-symbolic", score=50, run=None,
                 actions=None, kind="", copy=None, gicon=None, pixbuf=None, keep_open=False, pinnable=True,
                 gradient=None):
        self.gradient = gradient
        self.key, self.title, self.subtitle, self.icon, self.score = key, title, subtitle, icon, score
        self.run, self.actions, self.kind, self.copy = run, actions or [], kind, copy
        self.gicon, self.pixbuf, self.keep_open, self.pinnable = gicon, pixbuf, keep_open, pinnable


class FileIndex:
    """Background index of file and folder names under the configured roots.

    Built lazily (the first time the palette opens) and refreshed only when it is stale and the
    palette is being used, so an idle GlassToys never crawls the disk. The crawl runs at the
    lowest CPU priority and yields regularly so it never competes with the desktop.
    """

    SKIP = {"node_modules", "__pycache__", ".git", ".cache", "venv", ".venv", "site-packages", "target", "build",
            "dist", ".gradle", ".m2", ".npm", ".cargo", ".rustup", "snap", ".local", ".mozilla", ".config"}
    MAX_AGE = 900          # seconds before an index counts as stale
    YIELD_EVERY = 64       # directories scanned between short pauses

    def __init__(self):
        self.entries = []
        self.lock = threading.Lock()
        self.building = False
        self.built_at = 0
        self.roots = None

    def stale(self, roots):
        return self.roots != list(roots) or time.time() - self.built_at > self.MAX_AGE

    def ensure(self, roots):
        """Build or refresh the index if it is missing, stale or for other folders."""
        if self.stale(roots):
            self.build(roots)

    def clear(self):
        with self.lock:
            self.entries = []
        self.built_at = 0
        self.roots = None

    def build(self, roots, limit=250000, depth=7):
        if self.building:
            return
        self.building = True
        roots = list(roots)

        def work():
            try:
                os.nice(19)     # Linux: lowers only this thread, not the GTK main loop
            except OSError:
                pass
            out = []
            scanned = 0
            for root in roots:
                root = os.path.expanduser(root)
                stack = [(root, 0)]
                while stack and len(out) < limit:
                    d, lvl = stack.pop()
                    scanned += 1
                    if scanned % self.YIELD_EVERY == 0:
                        time.sleep(0.005)   # release the GIL so the UI stays smooth
                    try:
                        with os.scandir(d) as it:
                            for e in it:
                                n = e.name
                                if n.startswith(".") or n in self.SKIP:
                                    continue
                                try:
                                    is_dir = e.is_dir(follow_symlinks=False)
                                except OSError:
                                    continue
                                out.append((n.lower(), e.path, is_dir))
                                if is_dir and lvl < depth:
                                    stack.append((e.path, lvl + 1))
                    except OSError:
                        continue
            with self.lock:
                self.entries = out
            self.built_at = time.time()
            self.roots = roots
            self.building = False
        threading.Thread(target=work, daemon=True, name="glasstoys-file-index").start()

    def search(self, q, limit=12):
        q = q.lower().strip()
        if len(q) < 2:
            return []
        with self.lock:
            entries = self.entries
        hits = []
        for name, path, is_dir in entries:
            if q in name:
                score = 100 if name == q else 90 if name.startswith(q) else 70
                hits.append((score - len(path) * 0.02 + (3 if is_dir else 0), path, is_dir))
                if len(hits) > 600:
                    break
        hits.sort(key=lambda h: -h[0])
        return hits[:limit]


class Palette(glass.GlassWindow):
    def __init__(self, module):
        super().__init__(kind="popup", radius=26, shadow=34, header=False)
        self.m = module
        self.set_wmclass("glasstoys-palette", "GlassToys")
        self.set_title("Command Palette")
        self.set_keep_above(True)
        self.set_skip_taskbar_hint(True)
        self.set_skip_pager_hint(True)
        self.set_type_hint(Gdk.WindowTypeHint.DIALOG)
        self.results = []
        self.action_mode = None
        self.width = 720
        self._had_focus = False
        self._query_source = 0
        self._height_anim = None
        self.cur_h = 0

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        bar = Gtk.Box(spacing=12)
        bar.set_margin_start(20)
        bar.set_margin_end(18)
        bar.set_margin_top(14)
        bar.set_margin_bottom(14)
        self.lead = glass.icon_image("system-search-symbolic", 24, "dim")
        bar.pack_start(self.lead, False, False, 0)
        self.entry = Gtk.Entry()
        self.entry.get_style_context().add_class("hero-search")
        self.entry.set_placeholder_text("Search apps, files, maths, commands…")
        self.entry.connect("changed", self._changed)
        self.entry.connect("key-press-event", self._entry_key)
        bar.pack_start(self.entry, True, True, 0)
        self.mode_chip = label("", "badge")
        self.mode_chip.set_valign(Gtk.Align.CENTER)
        self.mode_chip.set_no_show_all(True)
        bar.pack_end(self.mode_chip, False, False, 0)
        box.pack_start(bar, False, False, 0)
        self.sep = glass.separator()
        self.sep.set_margin_start(0)
        self.sep.set_margin_end(0)
        box.pack_start(self.sep, False, False, 0)
        self.list = Gtk.ListBox()
        self.list.set_selection_mode(Gtk.SelectionMode.BROWSE)
        self.list.set_activate_on_single_click(module.s("single_click"))
        self.list.connect("row-activated", lambda _l, r: self.activate_row(r))
        self.list.set_header_func(self._header)
        self.list.set_margin_top(6)
        self.list.set_margin_bottom(6)
        self.scroller = scrolled(self.list)
        box.pack_start(self.scroller, True, True, 0)
        self.footer = Gtk.Box(spacing=14)
        self.footer.set_margin_start(18)
        self.footer.set_margin_end(18)
        self.footer.set_margin_bottom(10)
        self.footer.set_margin_top(4)
        self.foot_left = label("", "faint", "small", ellipsize=True)
        self.footer.pack_start(self.foot_left, True, True, 0)
        for keys, text in ((["↵"], "open"), (["Ctrl", "↵"], "alternate"), (["Tab"], "actions"), (["Alt", "1–9"], "quick")):
            hb = Gtk.Box(spacing=3)
            for k in keys:
                hb.pack_start(glass.kbd(k), False, False, 0)
            hb.pack_start(label(text, "faint", "small"), False, False, 2)
            self.footer.pack_end(hb, False, False, 0)
        box.pack_start(self.footer, False, False, 0)
        self.add(box)
        self.connect("key-press-event", self._key)
        self.connect("focus-in-event", lambda *_: setattr(self, "_had_focus", True))
        self.connect("focus-out-event", self._focus_out)
        self.connect("delete-event", lambda *_: (self.close_palette(), True)[1])

    # ── geometry ──
    def _bar_height(self):
        return 66

    def _target_height(self, n_rows, n_headers):
        if n_rows == 0:
            return self._bar_height()
        rows = min(n_rows, int(self.m.s("visible_rows")))
        return self._bar_height() + 1 + 12 + rows * ROW_H + min(n_headers, 3) * 26 + 36

    def _resize_to(self, h, animate=True):
        target = h
        if self._height_anim:
            self._height_anim.cancel()
        start = self.cur_h or target
        self.cur_h = target
        sep_visible = target > self._bar_height()
        self.sep.set_visible(sep_visible)
        self.scroller.set_visible(sep_visible)
        self.footer.set_visible(sep_visible)
        if not animate or start == target or not self.get_visible():
            self.resize(self.width + 2 * self.margin, target + 2 * self.margin)
            return

        def step(t):
            hh = int(start + (target - start) * t)
            self.resize(self.width + 2 * self.margin, hh + 2 * self.margin)
        self._height_anim = glass.animate(170, step, ease=glass.ease_out_cubic)

    def open(self, text=""):
        self.action_mode = None
        mon = self.m.target_monitor()
        self.width = int(self.m.s("width"))
        x = mon["x"] + (mon["width"] - self.width) // 2
        y = mon["y"] + int(mon["height"] * 0.2)
        # only the area the palette can cover, at its tallest (all rows and section headers)
        self.capture_backdrop_around(x, y, self.width, self._target_height(10 ** 6, 3))
        self.move_glass(x, y)
        keep = self.m.s("keep_text") and not text
        if not keep:
            self.entry.set_text(text)
        self.outer.show_all()
        self.mode_chip.hide()
        self.refresh()
        self.cur_h = 0
        self._resize_to(self._target_height(len(self.results), 0), animate=False)
        self._had_focus = False
        self.fade_in(dy=12, duration=220)
        glass.present_focused(self, self.m.app.startup_id)
        self.entry.grab_focus()
        if keep:
            self.entry.select_region(0, -1)
        else:
            self.entry.set_position(-1)

    def close_palette(self, done=None):
        self.fade_out(done, duration=120)

    def _focus_out(self, *_):
        if self._had_focus:
            GLib.timeout_add(80, lambda: (not self.is_active() and self.get_visible() and self.close_palette(), False)[1])
        return False

    # ── query ──
    def _changed(self, *_):
        self.action_mode = None
        if self._query_source:
            GLib.source_remove(self._query_source)
        self._query_source = GLib.timeout_add(35, self._do_refresh)

    def _do_refresh(self):
        self._query_source = 0
        self.refresh()
        return False

    def refresh(self):
        q = self.entry.get_text()
        self.results, chip = self.m.query(q, self)
        if chip:
            self.mode_chip.set_text(chip)
            self.mode_chip.show()
        else:
            self.mode_chip.hide()
        self.show_results(self.results, home=not q.strip())

    def show_results(self, results, home=False):
        self._grouped = len({self.m.group_of(r) for r in results}) > 1
        for ch in self.list.get_children():
            self.list.remove(ch)
        for i, r in enumerate(results):
            self.list.add(self._row(r, i))
        self.list.show_all()
        first = self.list.get_row_at_index(0)
        if first:
            self.list.select_row(first)
            self.scroller.get_vadjustment().set_value(0)
        headers = len({self.m.group_of(r) for r in results}) if self._grouped else 0
        self._resize_to(self._target_height(len(results), headers))

    def _row(self, r, i):
        row = Gtk.ListBoxRow()
        row.get_style_context().add_class("result")
        row.result = r
        row.kind = r.kind
        b = Gtk.Box(spacing=12)
        b.set_size_request(-1, ROW_H - 16)
        icon = None
        if r.pixbuf is not None:
            icon = Gtk.Image.new_from_pixbuf(r.pixbuf)
        elif r.gicon is not None:
            icon = Gtk.Image.new_from_gicon(r.gicon, Gtk.IconSize.DND)
            icon.set_pixel_size(32)
        elif r.icon and len(r.icon) <= 2 and not r.icon.isascii():
            icon = label(r.icon, xalign=0.5)
            icon.set_markup(f"<span size='x-large'>{GLib.markup_escape_text(r.icon)}</span>")
            icon.set_size_request(32, 32)
        else:
            icon = glass.AppIcon(r.icon, r.gradient or self.m.KIND_GRADIENT.get(r.kind, "graphite"), 32)
        b.pack_start(icon, False, False, 0)
        texts = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=1)
        texts.set_valign(Gtk.Align.CENTER)
        t = label(r.title, ellipsize=True)
        if r.kind in ("calc", "convert"):
            t.get_style_context().add_class("title-3")
        texts.pack_start(t, False, False, 0)
        if r.subtitle:
            texts.pack_start(label(r.subtitle, "dim", "caption", ellipsize=True), False, False, 0)
        b.pack_start(texts, True, True, 0)
        if i < 9:
            b.pack_end(glass.kbd(f"Alt {i + 1}"), False, False, 0)
        kind_l = label(self.m.KIND_LABEL.get(r.kind, ""), "faint", "small")
        b.pack_end(kind_l, False, False, 4)
        row.add(b)
        return row

    def _header(self, row, before):
        if not getattr(self, "_grouped", False):
            row.set_header(None)
            return
        g = self.m.group_of(row.result)
        if before is None or self.m.group_of(before.result) != g:
            h = label(g.upper(), "section")
            h.set_margin_start(20)
            h.set_margin_top(8 if before is not None else 2)
            h.set_margin_bottom(2)
            row.set_header(h)
        else:
            row.set_header(None)

    # ── keys ──
    def _entry_key(self, _w, ev):
        k = ev.keyval
        if k in (Gdk.KEY_Down, Gdk.KEY_Up, Gdk.KEY_Page_Down, Gdk.KEY_Page_Up):
            self._move({Gdk.KEY_Down: 1, Gdk.KEY_Up: -1, Gdk.KEY_Page_Down: 6, Gdk.KEY_Page_Up: -6}[k])
            return True
        if k == Gdk.KEY_BackSpace and not self.entry.get_text() and self.action_mode is not None:
            self.exit_actions()
            return True
        return False

    def _move(self, d):
        rows = self.list.get_children()
        if not rows:
            return
        cur = self.list.get_selected_row()
        i = rows.index(cur) if cur in rows else -1
        r = rows[max(0, min(len(rows) - 1, i + d))]
        self.list.select_row(r)
        adj = self.scroller.get_vadjustment()
        a = r.get_allocation()
        if a.y < adj.get_value():
            adj.set_value(max(0, a.y - 30))
        elif a.y + a.height > adj.get_value() + adj.get_page_size():
            adj.set_value(a.y + a.height - adj.get_page_size())

    def _key(self, _w, ev):
        k = ev.keyval
        ctrl = ev.state & Gdk.ModifierType.CONTROL_MASK
        alt = ev.state & Gdk.ModifierType.MOD1_MASK
        if k == Gdk.KEY_Escape:
            if self.action_mode is not None:
                self.exit_actions()
            elif self.entry.get_text() and self.m.s("escape") == "clear":
                self.entry.set_text("")
            else:
                self.close_palette()
            return True
        if k in (Gdk.KEY_Return, Gdk.KEY_KP_Enter):
            r = self.list.get_selected_row()
            if r is not None:
                self.activate_row(r, secondary=bool(ctrl))
            return True
        if k == Gdk.KEY_Tab or (ctrl and k == Gdk.KEY_k):
            r = self.list.get_selected_row()
            if r is not None and self.action_mode is None:
                self.show_actions(r.result)
            return True
        if alt and Gdk.KEY_1 <= k <= Gdk.KEY_9:
            r = self.list.get_row_at_index(k - Gdk.KEY_1)
            if r is not None:
                if ev.state & Gdk.ModifierType.SHIFT_MASK or self.m.s("alt_number") == "select":
                    self.list.select_row(r)
                else:
                    self.activate_row(r)
            return True
        if ctrl and k == Gdk.KEY_c and not self.entry.get_selection_bounds():
            r = self.list.get_selected_row()
            if r is not None:
                util.set_clipboard_text(r.result.copy or r.result.title)
                self.m.osd("Copied", r.result.copy or r.result.title, icon="edit-copy-symbolic")
            return True
        if ctrl and k == Gdk.KEY_p:
            r = self.list.get_selected_row()
            if r is not None and r.result.pinnable:
                self.m.toggle_pin(r.result)
                self.refresh()
            return True
        if ctrl and k == Gdk.KEY_comma:
            self.close_palette(lambda: self.m.app.show_settings(self.m.id))
            return True
        return False

    # ── run ──
    def activate_row(self, row, secondary=False):
        r = row.result
        if self.action_mode is not None:
            fn = r.run
            self.close_palette()
            GLib.timeout_add(60, lambda: (fn(), False)[1])
            return
        if secondary and r.actions:
            fn = r.actions[0][2]
        else:
            fn = r.run
        if fn is None:
            return
        if r.key and r.pinnable:
            self.m.record(r)
        if r.keep_open:
            fn()
            return
        self.close_palette()
        GLib.timeout_add(60, lambda: (fn(), False)[1])

    def show_actions(self, r):
        acts = list(r.actions)
        if r.pinnable and r.key:
            pinned = r.key in self.m.state["pinned"]
            acts.append(("Unpin from Home" if pinned else "Pin to Home", "view-pin-symbolic",
                         lambda: (self.m.toggle_pin(r), self.open(self.entry.get_text()))))
        acts.append(("Copy title", "edit-copy-symbolic", lambda: util.set_clipboard_text(r.copy or r.title)))
        self.action_mode = r
        self.mode_chip.set_text(f"Actions · {r.title[:28]}")
        self.mode_chip.show()
        res = [Result("", text, "", icon, run=fn, kind="action", pinnable=False) for text, icon, fn in acts]
        self.show_results(res)

    def exit_actions(self):
        self.action_mode = None
        self.refresh()


class CommandPalette(Module):
    id = "command_palette"
    name = "Command Palette"
    icon = "system-search-symbolic"
    gradient = "indigo"
    summary = "A Spotlight-style launcher: apps, files, windows, maths, commands and more."
    description = ("One box for everything: launch apps, switch windows, find files, do maths and unit "
                   "conversions, run commands, search the web, open settings, pick emoji, check the time "
                   "around the world, and trigger every GlassToys utility.")
    actions = [Action("open", "Open Command Palette", "<Alt><Super>space")]

    KIND_LABEL = {"app": "Application", "window": "Window", "file": "File", "folder": "Folder", "calc": "Calculator",
                  "convert": "Conversion", "web": "Web", "cmd": "Command", "system": "System", "settings": "Settings",
                  "emoji": "Emoji", "time": "Time", "glasstoys": "GlassToys", "bookmark": "Bookmark", "recent": "Recent",
                  "clip": "Clipboard", "process": "Process", "info": "System info", "action": ""}
    KIND_GROUP = {"app": "Applications", "window": "Open windows", "file": "Files", "folder": "Files",
                  "glasstoys": "GlassToys", "system": "System", "bookmark": "Bookmarks", "recent": "Recent files",
                  "settings": "Settings", "pinned": "Pinned", "recent_used": "Recent", "calc": "Calculator",
                  "convert": "Calculator", "web": "Web", "cmd": "Commands", "time": "World clock",
                  "emoji": "Emoji", "clip": "Clipboard history", "process": "Processes", "info": "System info",
                  "action": "Actions"}
    KIND_GRADIENT = {"app": "blue", "window": "teal", "file": "graphite", "folder": "blue", "calc": "orange",
                     "convert": "orange", "web": "cyan", "cmd": "graphite", "system": "red", "settings": "graphite",
                     "time": "indigo", "glasstoys": "indigo", "bookmark": "yellow", "recent": "graphite",
                     "clip": "green", "process": "red", "info": "mint", "action": "graphite"}

    def __init__(self, app):
        super().__init__(app)
        self.palette = None
        self._prewarm = None
        self.state = load_json(STATE_FILE, {"usage": {}, "pinned": [], "commands": []})
        for k in ("usage", "pinned", "commands"):
            self.state.setdefault(k, {} if k == "usage" else [])
        self.files = FileIndex()
        self._apps = None
        self._apps_at = 0
        self.monitor = Gio.AppInfoMonitor.get()
        self.monitor.connect("changed", lambda *_: setattr(self, "_apps", None))

    def schema(self):
        return [
            Group("Window", [
                Choice("monitor", "Open on", "pointer", options=[
                    ("pointer", "The monitor with the pointer"), ("focused", "The monitor with the focused window"),
                    ("primary", "The primary monitor")]),
                Number("width", "Width", 720, min=520, max=1100, step=20, unit="px"),
                Number("visible_rows", "Visible results", 8, min=4, max=14),
                Switch("keep_text", "Keep the last search", False, "Reopen with the previous text selected."),
                Choice("escape", "Esc key", "clear", options=[("clear", "Clear the search, then close"),
                                                               ("close", "Close straight away")]),
                Choice("alt_number", "Alt + number", "run", options=[("run", "Runs that result"),
                                                                       ("select", "Selects that result")]),
                Switch("single_click", "Open results with a single click", True),
            ]),
            Group("Home", [
                Switch("show_recent", "Show recently used items", True),
                Number("recent_count", "How many", 5, min=1, max=12),
            ]),
            Group("Search", [
                Choice("engine", "Web search engine", "duckduckgo", options=[(k, v[0]) for k, v in ENGINES.items()]),
                Switch("search_files", "Search file names", True, "Indexes names (not contents) of files in the "
                       "folders below, the first time you open the palette. It refreshes in the background, "
                       "at most every 15 minutes and only while you use the palette."),
                Lines("file_roots", "Folders to index", ["~"], "One per line.", when={"search_files": True}, height=60),
                Switch("include_windows", "Include open windows in results", True),
                Switch("paste_emoji", "Paste emoji into the active app", True, "Otherwise they're only copied."),
                Choice("terminal", "Terminal for commands", "auto", options=[
                    ("auto", "Detect automatically"), ("gnome-terminal", "GNOME Terminal"), ("kgx", "Console"),
                    ("ptyxis", "Ptyxis"), ("kitty", "kitty"), ("alacritty", "Alacritty"), ("wezterm", "WezTerm"),
                    ("xterm", "XTerm")]),
            ]),
            Group("Bookmarks", [
                Lines("bookmarks", "Quick links", ["gh = https://github.com/search?q={query}",
                                                   "yt = https://www.youtube.com/results?search_query={query}",
                                                   "wiki = https://en.wikipedia.org/wiki/Special:Search?search={query}",
                                                   "Downloads = ~/Downloads"],
                      "One per line as “keyword = URL, folder, file or command”. Use {query} for what you type "
                      "after the keyword, e.g. “gh glasstoys”.", height=110),
            ]),
            Group("Prefixes", [Info("=  calculator  ·  >  run a command  ·  ??  web search  ·  /  or  ~  browse files  ·  "
                                    "$  GNOME settings  ·  :  emoji  ·  <  windows  ·  time  world clock  ·  "
                                    "cb  clipboard history  ·  kill  quit a process  ·  sys  system info")]),
        ]

    def start(self):
        # the file index is built on first use, not at login; the (hidden) window is built
        # once the daemon is idle so the first open doesn't pay for it
        self._prewarm = util.IdleSteps([self._build_palette, self._lay_out_palette, capture.warm_up], 1500)

    def _lay_out_palette(self):
        """Lay the hidden palette out once (styles, fonts, icons) so the first open is quick."""
        if self.palette is not None and not self.palette.get_visible():
            self.palette.outer.show_all()
            self.palette.refresh()
            self.palette.get_preferred_size()

    def _build_palette(self):
        if self.palette is None:
            self.palette = Palette(self)
            self.KIND_GROUP["recent_used"] = "Recent"
            self.KIND_GROUP["pinned"] = "Pinned"
        return self.palette

    def stop(self):
        if self._prewarm is not None:
            self._prewarm.cancel()
            self._prewarm = None
        self.files.clear()
        if self.palette is not None:
            self.palette.destroy()
            self.palette = None

    def _file_roots(self):
        return self.s("file_roots") or ["~"]

    def on_setting(self, key, value):
        if key in ("search_files", "file_roots"):
            if not self.s("search_files"):
                self.files.clear()
            elif self.files.built_at:      # only rebuild an index that is already in use
                self.files.build(self._file_roots())
        if key == "single_click" and self.palette is not None:
            self.palette.list.set_activate_on_single_click(value)

    def target_monitor(self):
        mode = self.s("monitor")
        if mode == "primary":
            for m in capture.monitors():
                if m["primary"]:
                    return m
        if mode == "focused":
            w = wm.active_window()
            if w is not None:
                x, y, ww, hh = w.get_geometry()
                return capture.monitor_at(x + ww // 2, y + hh // 2)
        return capture.monitor_at_pointer()

    # ── state ──
    def save_state(self):
        atomic_write_json(STATE_FILE, self.state)

    def record(self, r):
        u = self.state["usage"].get(r.key, [0, 0, r.title, r.kind])
        self.state["usage"][r.key] = [u[0] + 1, time.time(), r.title, r.kind]
        if len(self.state["usage"]) > 400:
            items = sorted(self.state["usage"].items(), key=lambda kv: -self._frecency(kv[1]))[:300]
            self.state["usage"] = dict(items)
        self.save_state()

    @staticmethod
    def _frecency(u):
        count, last = u[0], u[1]
        age_days = (time.time() - last) / 86400
        return count * (4 if age_days < 1 else 2 if age_days < 7 else 1 if age_days < 30 else 0.5)

    def boost(self, key):
        u = self.state["usage"].get(key)
        return min(30, self._frecency(u) * 3) if u else 0

    def toggle_pin(self, r):
        if r.key in self.state["pinned"]:
            self.state["pinned"].remove(r.key)
        else:
            self.state["pinned"].append(r.key)
            self.state["usage"].setdefault(r.key, [0, time.time(), r.title, r.kind])
        self.save_state()

    # ── providers ──
    def apps(self):
        if self._apps is None or time.time() - self._apps_at > 300:
            out = []
            for info in Gio.AppInfo.get_all():
                if not info.should_show():
                    continue
                keywords = ""
                if isinstance(info, Gio.DesktopAppInfo):
                    keywords = " ".join(info.get_keywords() or []) + " " + (info.get_generic_name() or "")
                out.append((info, (info.get_display_name() or info.get_name() or "").lower(), keywords.lower(),
                            (info.get_executable() or "").rsplit("/", 1)[-1].lower()))
            self._apps = out
            self._apps_at = time.time()
        return self._apps

    def app_result(self, info, score=50):
        key = f"app:{info.get_id()}"
        actions = []
        if isinstance(info, Gio.DesktopAppInfo):
            for act in info.list_actions() or []:
                actions.append((info.get_action_name(act), "go-next-symbolic",
                                lambda info=info, act=act: info.launch_action(act, self._launch_ctx())))
            fn = info.get_filename()
            if fn:
                actions.append(("Show the .desktop file", "folder-open-symbolic", lambda fn=fn: util.reveal_path(fn)))
        return Result(key, info.get_display_name() or info.get_name(), info.get_description() or "",
                      score=score + self.boost(key), run=lambda: self.launch(info), actions=actions, kind="app",
                      gicon=info.get_icon())

    def _launch_ctx(self):
        ctx = Gdk.Display.get_default().get_app_launch_context()
        ctx.set_timestamp(Gtk.get_current_event_time())
        return ctx

    def launch(self, info, files=None):
        try:
            util.launch_app(info, files, self._launch_ctx())
        except GLib.Error as e:
            self.osd("Couldn't open", e.message, icon="dialog-warning-symbolic", gradient="orange")

    def open_path(self, path):
        util.open_path(os.path.expanduser(path))

    def terminal_cmd(self, command):
        pref = self.s("terminal")
        terms = [pref] if pref != "auto" else ["gnome-terminal", "kgx", "ptyxis", "kitty", "alacritty", "wezterm",
                                               "konsole", "xfce4-terminal", "xterm"]
        hold = f"{command}; echo; echo '[process finished, press Enter]'; read _"
        for t in terms:
            if shutil.which(t):
                if t in ("gnome-terminal", "kgx", "ptyxis"):
                    return [t, "--", "bash", "-lc", hold]
                if t in ("kitty", "alacritty"):
                    return [t, "-e", "bash", "-lc", hold]
                if t == "wezterm":
                    return [t, "start", "--", "bash", "-lc", hold]
                return [t, "-e", "bash", "-lc", hold]
        return None

    def run_command(self, cmd, in_terminal=False):
        hist = [c for c in self.state["commands"] if c != cmd]
        self.state["commands"] = [cmd] + hist[:49]
        self.save_state()
        if in_terminal:
            argv = self.terminal_cmd(cmd)
            if argv:
                subprocess.Popen(argv, start_new_session=True, cwd=os.path.expanduser("~"),
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                return
        subprocess.Popen(["bash", "-lc", cmd], start_new_session=True, cwd=os.path.expanduser("~"),
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def web(self, q):
        name, url = ENGINES.get(self.s("engine"), ENGINES["duckduckgo"])
        util.open_uri(url.replace("{q}", urllib.parse.quote_plus(q)))

    def _paste_text(self, text):
        util.set_clipboard_text(text)
        if self.s("paste_emoji"):
            GLib.timeout_add(220, lambda: (self.app.x11.paste(), False)[1])
        else:
            self.osd("Copied", text, icon="edit-copy-symbolic")


    def windows(self):
        out = []
        for w in wm.app_windows(include_minimized=True, all_workspaces=True):
            app = wm.desktop_app_for(w)
            out.append((w, app))
        return out

    def window_result(self, w, app, score):
        name = w.get_name() or "Window"
        sub = (app.get_display_name() if app else w.get_class_group_name() or "") + \
            (" · minimised" if w.is_minimized() else "")
        pb = w.get_icon()
        return Result(f"win:{w.get_xid()}", name, sub, score=score, kind="window", pixbuf=pb.scale_simple(32, 32,
                      GdkPixbuf.InterpType.BILINEAR) if pb else None, pinnable=False,
                      run=lambda: wm.activate(w), actions=[("Close window", "window-close-symbolic",
                                                           lambda: w.close(Gtk.get_current_event_time()))])

    def file_result(self, path, is_dir, score, kind=None):
        home = os.path.expanduser("~")
        disp = path.replace(home, "~", 1)
        gicon = None
        try:
            ct = Gio.content_type_guess(path, None)[0] if not is_dir else "inode/directory"
            gicon = Gio.content_type_get_icon(ct)
        except Exception:
            pass
        return Result(f"file:{path}", os.path.basename(path) or path, os.path.dirname(disp) or disp, score=score,
                      kind=kind or ("folder" if is_dir else "file"), gicon=gicon,
                      run=lambda: self.open_path(path), copy=path,
                      actions=[("Show in Files", "folder-open-symbolic", lambda: util.reveal_path(path)),
                               ("Copy path", "edit-copy-symbolic", lambda: util.set_clipboard_text(path)),
                               ("Open in terminal", "utilities-terminal-symbolic",
                                lambda: self.run_command(f"cd {shlex.quote(path if is_dir else os.path.dirname(path))} && exec bash", True))])

    def system_results(self):
        def gdbus(*args):
            subprocess.Popen(["gdbus", "call", "--session"] + list(args), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

        def toggle_dark():
            s = Gio.Settings.new("org.gnome.desktop.interface")
            dark = s.get_string("color-scheme") == "prefer-dark"
            s.set_string("color-scheme", "default" if dark else "prefer-dark")
            theme = s.get_string("gtk-theme")
            if theme.startswith("Yaru"):
                base = theme.replace("-dark", "")
                s.set_string("gtk-theme", base if dark else base + "-dark")

        def empty_trash():
            trash = os.path.expanduser("~/.local/share/Trash")
            for sub in ("files", "info"):
                d = os.path.join(trash, sub)
                for n in os.listdir(d) if os.path.isdir(d) else []:
                    p = os.path.join(d, n)
                    shutil.rmtree(p, ignore_errors=True) if os.path.isdir(p) and not os.path.islink(p) else os.unlink(p)
            self.osd("Trash emptied", icon="user-trash-symbolic", gradient="graphite")

        items = [
            ("Lock screen", "lock screen", "system-lock-screen-symbolic",
             lambda: gdbus("--dest", "org.gnome.ScreenSaver", "--object-path", "/org/gnome/ScreenSaver",
                           "--method", "org.gnome.ScreenSaver.Lock")),
            ("Log out", "log out sign out logout", "system-log-out-symbolic",
             lambda: subprocess.Popen(["gnome-session-quit", "--logout"])),
            ("Suspend", "suspend sleep", "weather-clear-night-symbolic",
             lambda: subprocess.Popen(["systemctl", "suspend"])),
            ("Restart…", "restart reboot", "system-reboot-symbolic",
             lambda: subprocess.Popen(["gnome-session-quit", "--reboot"])),
            ("Shut down…", "shut down shutdown power off", "system-shutdown-symbolic",
             lambda: subprocess.Popen(["gnome-session-quit", "--power-off"])),
            ("Empty Trash", "empty trash bin recycle", "user-trash-symbolic", empty_trash),
            ("Toggle dark mode", "dark mode light mode theme", "weather-clear-night-symbolic", toggle_dark),
            ("Open Trash", "trash bin recycle", "user-trash-symbolic", lambda: util.open_uri("trash:///")),
            ("GlassToys settings", "glasstoys settings preferences", "emblem-system-symbolic",
             lambda: self.app.show_settings()),
        ]
        return items

    def glasstoys_results(self):
        out = []
        for m in self.app.modules:
            if not (m.enabled and m.running):
                continue
            for a in m.actions:
                if a.launcher and m is not self:
                    out.append((a.label, f"{m.name}", m.icon, m.gradient,
                                lambda m=m, a=a: self.app.handle({"cmd": "run", "module": m.id, "action": a.id})))
            for title, sub, icon, cb in m.launcher_items():
                out.append((title, sub, icon, m.gradient, cb))
        return out

    def bookmarks(self):
        out = []
        for ln in self.s("bookmarks") or []:
            if "=" in ln:
                k, target = ln.split("=", 1)
                if k.strip() and target.strip():
                    out.append((k.strip(), target.strip()))
        return out

    def open_target(self, target, q=""):
        t = target.replace("{query}", urllib.parse.quote_plus(q) if "://" in target else q)
        if re.match(r"^[a-z][a-z0-9+.-]*://", t):
            util.open_uri(t)
        elif os.path.exists(os.path.expanduser(t)):
            self.open_path(t)
        else:
            self.run_command(t)

    def recent_files(self, q):
        path = os.path.expanduser("~/.local/share/recently-used.xbel")
        try:
            st = os.stat(path)
            if getattr(self, "_recent_mtime", None) != st.st_mtime:
                root = ET.parse(path).getroot()
                items = []
                for bm in root.iter("bookmark"):
                    href = bm.get("href", "")
                    if href.startswith("file://"):
                        items.append((bm.get("modified", ""), GLib.filename_from_uri(href)[0]))
                items.sort(reverse=True)
                self._recent = [p for _m, p in items[:300]]
                self._recent_mtime = st.st_mtime
        except (OSError, ET.ParseError, GLib.Error):
            self._recent = getattr(self, "_recent", [])
        out = []
        for p in self._recent:
            s = fuzzy(q, os.path.basename(p))
            if s >= 60 and os.path.exists(p):
                out.append((s, p))
        return out[:5]

    def sysinfo(self):
        rows = []
        try:
            with open("/proc/loadavg") as f:
                la = f.read().split()[:3]
            rows.append(("CPU load", f"{la[0]} · {la[1]} · {la[2]} (1, 5, 15 min) on {os.cpu_count()} cores"))
            mem = {}
            with open("/proc/meminfo") as f:
                for ln in f:
                    k, v = ln.split(":", 1)
                    mem[k] = int(v.split()[0]) * 1024
            used = mem["MemTotal"] - mem["MemAvailable"]
            rows.append(("Memory", f"{glass.human_size(used)} of {glass.human_size(mem['MemTotal'])} used "
                                   f"({used * 100 // mem['MemTotal']}%)"))
            du = shutil.disk_usage("/")
            rows.append(("Disk /", f"{glass.human_size(du.used)} of {glass.human_size(du.total)} used "
                                   f"({du.used * 100 // du.total}%), {glass.human_size(du.free)} free"))
            with open("/proc/uptime") as f:
                up = float(f.read().split()[0])
            rows.append(("Uptime", util.fmt_duration(up, short=True)))
            from .awake import battery_percent
            cap, status = battery_percent()
            if cap is not None:
                rows.append(("Battery", f"{cap}% · {status}"))
        except (OSError, ValueError, KeyError):
            pass
        return rows

    def processes(self, q):
        out = []
        me = os.getuid()
        for pid in os.listdir("/proc"):
            if not pid.isdigit():
                continue
            try:
                if os.stat(f"/proc/{pid}").st_uid != me:
                    continue
                with open(f"/proc/{pid}/comm") as f:
                    comm = f.read().strip()
            except OSError:
                continue
            s = fuzzy(q, comm) if q else 50
            if s >= 60:
                out.append((s, int(pid), comm))
        out.sort(key=lambda t: -t[0])
        return out[:10]

    # ── the query engine ──
    def query(self, text, palette):
        q = text.strip()
        ql = q.lower()
        results = []
        chip = None

        if not q:
            return self.home(), None

        # explicit prefixes
        if q.startswith(">"):
            cmd = q[1:].strip()
            chip = "Run command"
            if cmd:
                results.append(Result("", cmd, "Run in the background  ·  Ctrl+Enter runs it in a terminal",
                                      "utilities-terminal-symbolic", 100, run=lambda: self.run_command(cmd),
                                      actions=[("Run in a terminal", "utilities-terminal-symbolic",
                                                lambda: self.run_command(cmd, True))], kind="cmd", pinnable=False))
            for c in self.state["commands"]:
                if not cmd or cmd.lower() in c.lower():
                    if c != cmd:
                        results.append(Result("", c, "From your history", "document-open-recent-symbolic", 50,
                                              run=lambda c=c: self.run_command(c),
                                              actions=[("Run in a terminal", "utilities-terminal-symbolic",
                                                        lambda c=c: self.run_command(c, True))], kind="cmd", pinnable=False))
            return results[:30], chip
        if q.startswith("??"):
            term = q[2:].strip()
            chip = "Web search"
            if term:
                results.append(Result("", f"Search for “{term}”", ENGINES.get(self.s("engine"), ENGINES["duckduckgo"])[0],
                                      "web-browser-symbolic", 100, run=lambda: self.web(term), kind="web", pinnable=False))
            return results, chip
        if q.startswith("$"):
            term = q[1:].strip().lower()
            chip = "GNOME Settings"
            for pid, name, icon in SETTINGS_PANELS:
                s = max(fuzzy(term, name), fuzzy(term, pid)) if term else 50
                if s:
                    results.append(Result(f"settings:{pid}", name, "GNOME Settings", icon, s,
                                          run=lambda pid=pid: subprocess.Popen(["gnome-control-center", pid]),
                                          kind="settings"))
            results.sort(key=lambda r: -r.score)
            return results, chip
        if q.startswith(":") and len(q) > 1:
            from .. import emoji_data
            chip = "Emoji"
            for e in emoji_data.search(q[1:], 40):
                results.append(Result("", e.name.capitalize(), "Enter types it  ·  Ctrl+C copies", e.chars, 50,
                                      run=lambda ch=e.chars: self._paste_text(ch), kind="emoji", copy=e.chars,
                                      pinnable=False))
            return results, chip
        if q.startswith("<"):
            term = q[1:].strip().lower()
            chip = "Windows"
            for w, app in self.windows():
                name = f"{w.get_name() or ''} {app.get_display_name() if app else ''}"
                s = fuzzy(term, name) if term else 50
                if s:
                    results.append(self.window_result(w, app, s))
            results.sort(key=lambda r: -r.score)
            return results, chip
        if q.startswith(("/", "~")):
            chip = "Files"
            path = os.path.expanduser(q)
            d, part = (path, "") if path.endswith("/") else os.path.split(path)
            try:
                names = sorted(os.listdir(d or "/"), key=str.lower)
            except OSError:
                names = []
            for n in names:
                if n.startswith(".") and not part.startswith("."):
                    continue
                s = fuzzy(part.lower(), n) if part else 50
                if s:
                    full = os.path.join(d or "/", n)
                    isdir = os.path.isdir(full)
                    r = self.file_result(full, isdir, s + (5 if isdir else 0))
                    if isdir:
                        r.actions.insert(0, ("Browse into", "go-next-symbolic",
                                             lambda full=full: palette.open(full.replace(os.path.expanduser("~"), "~", 1) + "/")))
                    results.append(r)
            results.sort(key=lambda r: -r.score)
            if os.path.exists(path) and not results:
                results.append(self.file_result(path, os.path.isdir(path), 100))
            return results[:60], chip
        if ql.startswith("cb") and (len(ql) == 2 or ql[2] == " "):
            chip = "Clipboard history"
            term = ql[2:].strip()
            pm = self.app.by_id.get("advanced_paste")
            for t in (pm.history_entries() if pm else []):
                if not term or term in t.lower():
                    results.append(Result("", " ".join(t.split())[:120], f"{len(t)} characters", "edit-paste-symbolic",
                                          50, run=lambda t=t: self._paste_text(t), kind="clip", copy=t, pinnable=False))
            return results[:40], chip
        if ql.startswith("kill"):
            chip = "Processes"
            term = ql[4:].strip()
            for s, pid, comm in self.processes(term):
                results.append(Result("", f"Quit {comm}", f"PID {pid}  ·  Ctrl+Enter forces it", "process-stop-symbolic", s,
                                      run=lambda pid=pid: os.kill(pid, signal.SIGTERM),
                                      actions=[("Force quit (SIGKILL)", "process-stop-symbolic",
                                                lambda pid=pid: os.kill(pid, signal.SIGKILL))], kind="process", pinnable=False))
            return results, chip
        if ql in ("sys", "system", "system info", "sysinfo", "cpu", "memory", "ram", "disk", "battery", "uptime"):
            chip = "System info"
            for title, value in self.sysinfo():
                results.append(Result("", value, title, "utilities-system-monitor-symbolic", 50, kind="info",
                                      copy=value, run=lambda v=value: util.set_clipboard_text(v), pinnable=False))
            return results, chip

        # calculator & conversions
        conv = calc.convert(q)
        if conv is not None:
            v, unit = conv
            txt = calc.format_number(round(v, 10))
            results.append(Result("", f"{txt} {unit}", f"{q}  ·  Enter copies", "accessories-calculator-symbolic",
                                  200, run=lambda t=txt: self._copy(t), kind="convert", copy=txt, pinnable=False))
        bc = calc.base_convert(q)
        if bc:
            for lab, val in bc:
                results.append(Result("", val, f"{lab}  ·  Enter copies", "accessories-calculator-symbolic", 190,
                                      run=lambda v=val: self._copy(v), kind="convert", copy=val, pinnable=False))
        if not results and (calc.LOOKS_MATHY.search(q) or q.startswith("=")):
            try:
                v = calc.evaluate(q)
                txt = calc.format_number(v)
                results.append(Result("", txt, f"{q.lstrip('= ')} =  ·  Enter copies", "accessories-calculator-symbolic",
                                      200, run=lambda t=txt: self._copy(t.replace(",", "")), kind="calc",
                                      copy=txt.replace(",", ""), pinnable=False))
            except calc.CalcError:
                if q.startswith("="):
                    chip = "Calculator"
        # time zones
        tm = re.match(r"^(?:time|clock)(?:\s+(?:in|at)?\s*(.+))?$", ql)
        if tm:
            results += self.time_results(tm.group(1) or "")

        # bookmarks with keywords
        first, _, rest = q.partition(" ")
        for k, target in self.bookmarks():
            if k.lower() == first.lower() and "{query}" in target:
                results.append(Result(f"bm:{k}", f"{k}: {rest or '…'}", target, "starred-symbolic", 180,
                                      run=lambda t=target, r=rest: self.open_target(t, r), kind="bookmark", pinnable=False))
            else:
                s = fuzzy(ql, k)
                if s >= 70:
                    results.append(Result(f"bm:{k}", k, target, "starred-symbolic", s + 5,
                                          run=lambda t=target: self.open_target(t, ""), kind="bookmark"))
        # apps
        for info, name, kw, exe in self.apps():
            s = max(fuzzy(ql, name), fuzzy(ql, exe) * 0.8, (fuzzy(ql, kw) * 0.7 if len(ql) > 2 else 0))
            if s >= 40:
                results.append(self.app_result(info, s))
        # glasstoys & system commands
        for title, sub, icon, grad, cb in self.glasstoys_results():
            s = fuzzy(ql, title + " " + sub)
            if s >= 60:
                results.append(Result(f"gt:{title}", title, sub, icon, s * 0.95 + self.boost(f"gt:{title}"),
                                      run=cb, kind="glasstoys", gradient=grad))
        for title, kw, icon, cb in self.system_results():
            s = max(fuzzy(ql, title), fuzzy(ql, kw) * 0.9)
            if s >= 65:
                results.append(Result(f"sys:{title}", title, "System", icon, s * 0.9 + self.boost(f"sys:{title}"),
                                      run=cb, kind="system"))
        for pid, name, icon in SETTINGS_PANELS:
            s = fuzzy(ql, name)
            if s >= 85 and len(ql) >= 3:
                results.append(Result(f"settings:{pid}", name, "GNOME Settings", icon, s * 0.7,
                                      run=lambda pid=pid: subprocess.Popen(["gnome-control-center", pid]), kind="settings"))
        # windows
        if self.s("include_windows") and len(ql) >= 2:
            for w, app in self.windows():
                s = fuzzy(ql, (w.get_name() or "") + " " + (app.get_display_name() if app else ""))
                if s >= 70:
                    results.append(self.window_result(w, app, s * 0.75))
        # files
        if len(ql) >= 3:
            for s, p in self.recent_files(ql):
                results.append(self.file_result(p, os.path.isdir(p), s * 0.6, kind="recent"))
            if self.s("search_files"):
                seen = {r.copy for r in results if r.copy}
                for s, p, isdir in self.files.search(ql, 8):
                    if p not in seen:
                        results.append(self.file_result(p, isdir, s * 0.5))
        results.sort(key=lambda r: -r.score)
        results = self.group(results[:40])
        # web fallback
        name = ENGINES.get(self.s("engine"), ENGINES["duckduckgo"])[0]
        results.append(Result("", f"Search the web for “{q}”", name, "web-browser-symbolic", 0,
                              run=lambda: self.web(q), kind="web", pinnable=False))
        if not q.startswith("=") and len(q) > 1 and " " in q.strip() or q.startswith("./"):
            results.append(Result("", f"Run “{q}”", "As a shell command", "utilities-terminal-symbolic", 0,
                                  run=lambda: self.run_command(q), kind="cmd", pinnable=False,
                                  actions=[("Run in a terminal", "utilities-terminal-symbolic", lambda: self.run_command(q, True))]))
        return results, chip

    def group_of(self, r):
        return self.KIND_GROUP.get(r.kind, self.KIND_LABEL.get(r.kind, "Results") or "Results")

    def group(self, results):
        """Keep results of a kind together, ordering the groups by their best match (like Spotlight)."""
        best, order = {}, []
        for r in results:
            g = self.group_of(r)
            if g not in best:
                best[g] = r.score
                order.append(g)
        rank = {g: i for i, g in enumerate(order)}
        return sorted(results, key=lambda r: rank[self.group_of(r)])

    def _copy(self, text):
        util.set_clipboard_text(text)
        self.osd("Copied", text, icon="accessories-calculator-symbolic", gradient="orange")

    def time_results(self, place):
        import zoneinfo
        out = []
        now = datetime.datetime.now().astimezone()
        if not place:
            out.append(Result("", now.strftime("%H:%M"), now.strftime("%A %-d %B %Y · ") + str(now.tzname()),
                              "preferences-system-time-symbolic", 210, kind="time", copy=now.strftime("%H:%M"),
                              run=lambda: self._copy(now.strftime("%Y-%m-%d %H:%M")), pinnable=False))
            return out
        p = place.strip().lower().replace(" ", "_")
        for tz in sorted(zoneinfo.available_timezones()):
            city = tz.rsplit("/", 1)[-1].lower()
            if city.startswith(p) or tz.lower() == p:
                t = datetime.datetime.now(zoneinfo.ZoneInfo(tz))
                diff = (t.utcoffset() - now.utcoffset()).total_seconds() / 3600
                hh, mm = divmod(int(round(abs(diff) * 60)), 60)
                span = f"{hh} h" + (f" {mm} min" if mm else "") if hh else f"{mm} min"
                rel = "same time as here" if diff == 0 else f"{span} {'ahead' if diff > 0 else 'behind'}"
                out.append(Result("", t.strftime("%H:%M"), f"{tz.replace('_', ' ')} · {t.strftime('%a %-d %b')} · {rel}",
                                   "preferences-system-time-symbolic", 205, kind="time", copy=t.strftime("%H:%M"),
                                   run=lambda t=t: self._copy(t.strftime("%H:%M")), pinnable=False))
                if len(out) >= 5:
                    break
        return out

    def home(self):
        results = []
        lookup = self._lookup
        for key in self.state["pinned"]:
            r = lookup(key)
            if r is not None:
                r.kind = "pinned"
                results.append(r)
        if self.s("show_recent"):
            recent = sorted(((k, u) for k, u in self.state["usage"].items() if k not in self.state["pinned"]),
                            key=lambda kv: -kv[1][1])
            n = 0
            for key, _u in recent:
                r = lookup(key)
                if r is not None:
                    r.kind = "recent_used"
                    results.append(r)
                    n += 1
                    if n >= int(self.s("recent_count")):
                        break
        if not results:
            # first run: suggest each utility's main action
            for m in self.app.modules:
                if m is self or not (m.enabled and m.running) or not m.actions or not m.actions[0].launcher:
                    continue
                a = m.actions[0]
                results.append(Result(f"gt:{a.label}", a.label, m.name, m.icon, 50, kind="glasstoys", gradient=m.gradient,
                                      run=lambda m=m, a=a: self.app.handle({"cmd": "run", "module": m.id,
                                                                            "action": a.id})))
        return results

    def _lookup(self, key):
        kind, _, rest = key.partition(":")
        if kind == "app":
            info = Gio.DesktopAppInfo.new(rest)
            return self.app_result(info) if info else None
        if kind == "file":
            return self.file_result(rest, os.path.isdir(rest), 50) if os.path.exists(rest) else None
        if kind == "settings":
            for pid, name, icon in SETTINGS_PANELS:
                if pid == rest:
                    return Result(key, name, "GNOME Settings", icon, 50,
                                  run=lambda pid=pid: subprocess.Popen(["gnome-control-center", pid]), kind="settings")
        if kind == "gt":
            for title, sub, icon, grad, cb in self.glasstoys_results():
                if title == rest:
                    return Result(key, title, sub, icon, 50, run=cb, kind="glasstoys", gradient=grad)
        if kind == "sys":
            for title, kw, icon, cb in self.system_results():
                if title == rest:
                    return Result(key, title, "System", icon, 50, run=cb, kind="system")
        if kind == "bm":
            for k, target in self.bookmarks():
                if k == rest:
                    return Result(key, k, target, "starred-symbolic", 50, run=lambda t=target: self.open_target(t), kind="bookmark")
        return None

    def do_open(self, text="", **_):
        if self.palette is not None and self.palette.get_visible():
            self.palette.close_palette()
            return True
        palette = self._build_palette()
        palette.open(text)
        if self.s("search_files"):
            # start (re)indexing once the palette has faded in: the indexing thread competes
            # with the main loop for the GIL, which slowed the open and its animation
            roots = self._file_roots()
            GLib.timeout_add(250, lambda: (self.running and self.files.ensure(roots), False)[1])
        return True
