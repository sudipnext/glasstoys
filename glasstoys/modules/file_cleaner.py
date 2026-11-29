"""File Cleaner: see what fills your disk (like ncdu, but visual) and clean it up safely."""

import collections
import hashlib
import heapq
import math
import os
import shutil
import stat
import subprocess
import threading
import time

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
import cairo
from gi.repository import Gdk, Gio, GLib, Gtk, Pango

from .. import glass, util
from ..glass import AppIcon, Segmented, button, human_size, label, scrolled
from .base import Action, Group, Info, Lines, Module, Switch

CATEGORIES = {
    "Videos": ("video-x-generic-symbolic", (1.0, 0.27, 0.23),
               "mp4 mkv mov avi webm wmv flv m4v mpg mpeg 3gp ts"),
    "Images": ("image-x-generic-symbolic", (1.0, 0.62, 0.04),
               "jpg jpeg png gif webp bmp tif tiff heic heif raw cr2 nef arw svg psd xcf ico avif"),
    "Audio": ("audio-x-generic-symbolic", (1.0, 0.18, 0.55), "mp3 flac wav ogg oga m4a aac opus wma aiff"),
    "Archives": ("package-x-generic-symbolic", (0.69, 0.32, 0.87),
                 "zip tar gz tgz bz2 xz zst 7z rar iso img deb rpm snap appimage dmg jar whl"),
    "Documents": ("x-office-document-symbolic", (0.04, 0.52, 1.0),
                  "pdf doc docx odt rtf txt md xls xlsx ods csv ppt pptx odp epub tex json xml yaml yml"),
    "Code": ("text-x-script-symbolic", (0.19, 0.82, 0.35),
             "py js ts tsx jsx c h cpp hpp rs go java kt rb php sh html css scss vue swift dart lua sql ipynb"),
}
EXT_CAT = {ext: cat for cat, (_i, _c, exts) in CATEGORIES.items() for ext in exts.split()}
OTHER_COLOR = (0.56, 0.56, 0.6)
VIRTUAL = {"/proc", "/sys", "/dev", "/run", "/tmp/.X11-unix", "/snap"}
JUNK_DIRS = {"node_modules": "Node.js packages", "__pycache__": "Python bytecode cache", ".venv": "Python virtualenv",
             "venv": "Python virtualenv", ".tox": "tox environments", ".pytest_cache": "pytest cache",
             ".mypy_cache": "mypy cache", ".next": "Next.js build cache", ".gradle": "Gradle cache",
             ".parcel-cache": "Parcel cache", ".turbo": "Turborepo cache", ".angular": "Angular cache"}
KEEP_FILES = 300


def category(name):
    ext = name.rsplit(".", 1)[-1].lower() if "." in name else ""
    return EXT_CAT.get(ext, "Other")


class Node:
    __slots__ = ("name", "size", "count", "children", "parent", "mtime", "is_dir", "merged", "error")

    def __init__(self, name, parent=None, is_dir=False, size=0, mtime=0.0):
        self.name, self.parent, self.is_dir = name, parent, is_dir
        self.size, self.count, self.mtime = size, 0 if is_dir else 1, mtime
        self.children = [] if is_dir else None
        self.merged = 0           # >0: stands for that many small files
        self.error = False

    @property
    def path(self):
        parts, n = [], self
        while n is not None:
            parts.append(n.name)
            n = n.parent
        p = parts[-1]
        for part in reversed(parts[:-1]):
            p = os.path.join(p, part)
        return p

    def sorted_children(self):
        return sorted(self.children or [], key=lambda c: -c.size)


class Scanner:
    def __init__(self, root, one_fs=True, skip=()):
        self.root_path = os.path.abspath(os.path.expanduser(root))
        self.one_fs = one_fs
        self.skip = {os.path.abspath(os.path.expanduser(s)) for s in skip if s}
        self.files = self.dirs = 0
        self.bytes = 0
        self.current = ""
        self.cancelled = False
        self.done = False
        self.error = None
        self.root = None
        self.largest = []          # heap of (size, path, mtime)
        self.old = []              # heap of (size, path, mtime) for files untouched > 1 year
        self.junk = []             # (path, label, node)
        self.inodes = set()
        self.started = time.monotonic()

    def run(self):
        try:
            st = os.lstat(self.root_path)
            self.dev = st.st_dev
            self.root = Node(self.root_path, None, True, 0, st.st_mtime)
            self.year_ago = time.time() - 365 * 86400
            self._scan(self.root, self.root_path)
        except OSError as e:
            self.error = str(e)
        self.done = True

    def _scan(self, node, path):
        if self.cancelled:
            return
        self.dirs += 1
        self.current = path
        files = []
        try:
            it = os.scandir(path)
        except OSError:
            node.error = True
            return
        with it:
            for e in it:
                if self.cancelled:
                    return
                try:
                    st = e.stat(follow_symlinks=False)
                except OSError:
                    continue
                if stat.S_ISDIR(st.st_mode):
                    full = e.path
                    if full in VIRTUAL or full in self.skip or (self.one_fs and st.st_dev != self.dev):
                        continue
                    child = Node(e.name, node, True, 0, st.st_mtime)
                    self._scan(child, full)
                    node.children.append(child)
                    node.size += child.size
                    node.count += child.count
                    if e.name in JUNK_DIRS and child.size > 1_000_000:
                        self.junk.append((child, JUNK_DIRS[e.name]))
                    elif e.name == "target" and os.path.exists(os.path.join(path, "Cargo.toml")) and child.size > 1_000_000:
                        self.junk.append((child, "Rust build output"))
                else:
                    if st.st_nlink > 1:
                        key = (st.st_dev, st.st_ino)
                        if key in self.inodes:
                            continue
                        self.inodes.add(key)
                    size = st.st_blocks * 512 if hasattr(st, "st_blocks") else st.st_size
                    self.files += 1
                    self.bytes += size
                    files.append((size, e.name, st.st_mtime))
                    if size > 1_000_000:
                        item = (size, e.path, st.st_mtime)
                        if len(self.largest) < 200:
                            heapq.heappush(self.largest, item)
                        elif size > self.largest[0][0]:
                            heapq.heapreplace(self.largest, item)
                        if st.st_mtime < self.year_ago:
                            if len(self.old) < 200:
                                heapq.heappush(self.old, item)
                            elif size > self.old[0][0]:
                                heapq.heapreplace(self.old, item)
        if len(files) > KEEP_FILES:
            files.sort(reverse=True)
            rest = files[KEEP_FILES:]
            files = files[:KEEP_FILES]
            m = Node(f"{len(rest):,} smaller files", node, False, sum(f[0] for f in rest), 0)
            m.merged = len(rest)
            m.count = len(rest)
            node.children.append(m)
            node.size += m.size
            node.count += m.count
        for size, name, mtime in files:
            node.children.append(Node(name, node, False, size, mtime))
            node.size += size
            node.count += 1


def dir_size(path):
    if shutil.which("du"):
        try:
            p = subprocess.run(["du", "-s", "--block-size=1", path], capture_output=True, text=True, timeout=120)
            return int(p.stdout.split()[0]) if p.stdout.strip() else 0
        except (OSError, ValueError, subprocess.SubprocessError):
            pass
    total = 0
    for root, dirs, files in os.walk(path, onerror=lambda e: None):
        for f in files:
            try:
                total += os.lstat(os.path.join(root, f)).st_blocks * 512
            except OSError:
                pass
    return total


def remove_node(node):
    """Detach a node and subtract its size from its ancestors."""
    p = node.parent
    if p is None:
        return
    if node in p.children:
        p.children.remove(node)
    while p is not None:
        p.size -= node.size
        p.count -= node.count
        p = p.parent


class Sunburst(Gtk.DrawingArea):
    RINGS = 4

    def __init__(self, view):
        super().__init__()
        self.v = view
        self.node = None
        self.hover = None
        self.segments = []
        self.set_size_request(420, 420)
        self.add_events(Gdk.EventMask.POINTER_MOTION_MASK | Gdk.EventMask.BUTTON_PRESS_MASK |
                        Gdk.EventMask.LEAVE_NOTIFY_MASK)
        self.connect("draw", self._draw)
        self.connect("motion-notify-event", self._motion)
        self.connect("button-press-event", self._click)
        self.connect("leave-notify-event", lambda *_: (setattr(self, "hover", None), self.queue_draw(),
                                                       self.v.hovered(None)))

    def set_node(self, node):
        self.node = node
        self.hover = None
        self.queue_draw()

    def _geom(self):
        a = self.get_allocation()
        R = min(a.width, a.height) / 2 - 10
        return a.width / 2, a.height / 2, R, R * 0.30

    def _color(self, top_index, depth, node):
        if not node.is_dir:
            cat = category(node.name)
            base = CATEGORIES[cat][1] if cat in CATEGORIES else OTHER_COLOR
            return tuple(c * 0.85 + 0.15 for c in base) if depth > 1 else base
        hue = (top_index * 0.618034 + 0.58) % 1.0
        import colorsys
        sat = max(0.25, 0.72 - depth * 0.12)
        light = min(0.78, 0.52 + depth * 0.06)
        return colorsys.hls_to_rgb(hue, light, sat)

    def _draw(self, _w, cr):
        self.segments = []
        if self.node is None or self.node.size <= 0:
            return
        cx, cy, R, r0 = self._geom()
        ring = (R - r0) / self.RINGS

        def walk(node, a0, a1, depth, top):
            if depth > self.RINGS or node.size <= 0:
                return
            angle = a0
            total = max(1, node.size)
            for i, ch in enumerate(node.sorted_children()):
                span = (a1 - a0) * ch.size / total
                if span < 0.004:
                    break
                ti = i if depth == 1 else top
                ri, ro = r0 + (depth - 1) * ring, r0 + depth * ring - 1.2
                self.segments.append((ri, ro, angle, angle + span, ch, depth, ti))
                if ch.is_dir and ch.children:
                    walk(ch, angle, angle + span, depth + 1, ti)
                angle += span
        walk(self.node, -math.pi / 2, 3 * math.pi / 2, 1, 0)
        for ri, ro, s, e, ch, depth, ti in self.segments:
            col = self._color(ti, depth, ch)
            hov = ch is self.hover
            gap = min(0.003, (e - s) * 0.15)      # a gap wider than the segment would wrap the arc
            cr.new_path()
            cr.arc(cx, cy, ro + (3 if hov else 0), s + gap, e - gap)
            cr.arc_negative(cx, cy, ri, e - gap, s + gap)
            cr.close_path()
            g = cairo.RadialGradient(cx, cy, ri, cx, cy, ro)
            g.add_color_stop_rgba(0, *col, 0.95 if hov else 0.78)
            g.add_color_stop_rgba(1, *(min(1, c * 1.12) for c in col), 1.0 if hov else 0.9)
            cr.set_source(g)
            cr.fill_preserve()
            cr.set_source_rgba(1, 1, 1, 0.35 if hov else 0.10)
            cr.set_line_width(1)
            cr.stroke()
        # glass centre
        glass.paint_shadow(cr, cx - r0, cy - r0, 2 * r0, 2 * r0, r0, spread=10, alpha=0.3, dy=3)
        cr.arc(cx, cy, r0 - 4, 0, 2 * math.pi)
        cr.set_source_rgba(1, 1, 1, 0.10 if glass.THEME.dark else 0.6)
        cr.fill_preserve()
        cr.set_source_rgba(1, 1, 1, 0.35)
        cr.set_line_width(1)
        cr.stroke()
        target = self.hover or self.node
        from gi.repository import PangoCairo
        for text, font, dy, alpha in ((human_size(target.size), "Sans Bold 17", -14, 1.0),
                                      ((target.name if target is not self.node or target.parent else
                                        os.path.basename(target.name) or target.name)[:22], "Sans 9.5", 10, 0.7),
                                      (("↑ up" if self.node.parent is not None and self.hover is None else ""),
                                       "Sans 8.5", 28, 0.5)):
            if not text:
                continue
            layout = PangoCairo.create_layout(cr)
            layout.set_font_description(Pango.FontDescription.from_string(font))
            layout.set_text(text, -1)
            tw, th = layout.get_pixel_size()
            cr.move_to(cx - tw / 2, cy + dy - th / 2)
            fg = glass.THEME.fg()
            cr.set_source_rgba(*fg, alpha)
            PangoCairo.show_layout(cr, layout)

    def _hit(self, x, y):
        cx, cy, R, r0 = self._geom()
        d = math.hypot(x - cx, y - cy)
        if d < r0:
            return "center"
        ang = math.atan2(y - cy, x - cx)
        if ang < -math.pi / 2:
            ang += 2 * math.pi
        for ri, ro, s, e, ch, depth, ti in self.segments:
            if ri <= d <= ro and s <= ang <= e:
                return ch
        return None

    def _motion(self, _w, e):
        h = self._hit(e.x, e.y)
        h = None if h == "center" else h
        if h is not self.hover:
            self.hover = h
            self.queue_draw()
            self.v.hovered(h)

    def _click(self, _w, e):
        h = self._hit(e.x, e.y)
        if h == "center":
            self.v.go_up()
        elif h is not None:
            if e.button == 3:
                self.v.context_menu(h, e)
            elif h.is_dir:
                self.v.navigate(h)
            else:
                self.v.select_node(h)


class SizeBar(Gtk.DrawingArea):
    def __init__(self, frac, color):
        super().__init__()
        self.frac, self.color = frac, color
        self.set_size_request(90, 6)
        self.set_valign(Gtk.Align.CENTER)
        self.connect("draw", self._draw)

    def _draw(self, _w, cr):
        a = self.get_allocation()
        glass.rounded_rect(cr, 0, 0, a.width, a.height, a.height / 2)
        cr.set_source_rgba(0.5, 0.5, 0.55, 0.25)
        cr.fill()
        if self.frac > 0:
            glass.rounded_rect(cr, 0, 0, max(a.height, a.width * self.frac), a.height, a.height / 2)
            cr.set_source_rgb(*self.color)
            cr.fill()


class CleanerWindow(glass.GlassWindow):
    def __init__(self, module):
        super().__init__(kind="app", radius=26, shadow=34, title="File Cleaner")
        self.m = module
        self.set_wmclass("glasstoys-cleaner", "GlassToys")
        self.set_glass_size(1140, 740)
        self.set_position(Gtk.WindowPosition.CENTER)
        self.scanner = None
        self.node = None
        self.selected = set()
        self.header.title.set_text("File Cleaner")
        self.stack = Gtk.Stack()
        self.stack.set_transition_type(Gtk.StackTransitionType.CROSSFADE)
        self.stack.set_transition_duration(200)
        self.stack.add_named(self._build_home(), "home")
        self.stack.add_named(self._build_scanning(), "scanning")
        self.stack.add_named(self._build_results(), "results")
        self.body.pack_start(self.stack, True, True, 0)
        self.connect("delete-event", lambda *_: (self._cancel_scan(), self.fade_out(self.hide), True)[2])
        self.connect("key-press-event", self._key)

    def _key(self, _w, ev):
        if ev.keyval == Gdk.KEY_BackSpace and self.stack.get_visible_child_name() == "results" and \
                not isinstance(self.get_focus(), Gtk.Entry):
            self.go_up()
            return True
        if ev.keyval == Gdk.KEY_Delete and self.selected:
            self.trash_selected()
            return True
        if ev.state & Gdk.ModifierType.CONTROL_MASK and ev.keyval in (Gdk.KEY_w, Gdk.KEY_q):
            self.close()
            return True
        return False

    # ── home ──
    def _build_home(self):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        box.set_margin_start(40)
        box.set_margin_end(40)
        box.set_margin_bottom(30)
        hero = Gtk.Box(spacing=18)
        hero.pack_start(AppIcon(self.m.icon, self.m.gradient, 64), False, False, 0)
        t = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        t.set_valign(Gtk.Align.CENTER)
        t.pack_start(label("What's using your space?", "title-1"), False, False, 0)
        t.pack_start(label("Pick a drive or folder to scan. Nothing is deleted without your say-so, and "
                           "deleted items go to the Trash.", "dim", wrap=True), False, False, 0)
        hero.pack_start(t, True, True, 0)
        box.pack_start(hero, False, False, 10)
        self.drives = Gtk.FlowBox()
        self.drives.set_selection_mode(Gtk.SelectionMode.NONE)
        self.drives.set_max_children_per_line(3)
        self.drives.set_min_children_per_line(2)
        self.drives.set_column_spacing(12)
        self.drives.set_row_spacing(12)
        self.drives.set_homogeneous(True)
        box.pack_start(self.drives, False, False, 12)
        other = Gtk.Box(spacing=8)
        other.pack_start(button("Scan a folder…", "folder-open-symbolic", "pill", cb=self.pick_folder), False, False, 0)
        other.pack_start(button("Cleanup suggestions", "starred-symbolic", "pill", cb=self.show_suggestions_only),
                         False, False, 0)
        box.pack_start(other, False, False, 8)
        self.recent_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        box.pack_start(self.recent_box, False, False, 6)
        return scrolled(box)

    def refresh_home(self):
        for ch in self.drives.get_children():
            self.drives.remove(ch)
        for name, path, total, used, free, icon in self.m.locations():
            self.drives.add(self._drive_card(name, path, total, used, free, icon))
        self.drives.show_all()

    def _drive_card(self, name, path, total, used, free, icon):
        c = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        c.get_style_context().add_class("card")
        inner = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        for side in ("start", "end", "top", "bottom"):
            getattr(inner, f"set_margin_{side}")(16)
        top = Gtk.Box(spacing=10)
        top.pack_start(AppIcon(icon, "blue" if path == os.path.expanduser("~") else "graphite", 34), False, False, 0)
        tt = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        tt.pack_start(label(name, "title-3", ellipsize=True), False, False, 0)
        tt.pack_start(label(path.replace(os.path.expanduser("~"), "~"), "faint", "small", ellipsize=True), False, False, 0)
        top.pack_start(tt, True, True, 0)
        inner.pack_start(top, False, False, 0)
        if total:
            frac = used / total
            col = (1.0, 0.27, 0.23) if frac > 0.9 else (1.0, 0.62, 0.04) if frac > 0.75 else glass.THEME.accent
            bar = SizeBar(frac, col)
            bar.set_size_request(-1, 8)
            inner.pack_start(bar, False, False, 0)
            inner.pack_start(label(f"{human_size(used)} used of {human_size(total)} · {human_size(free)} free",
                                   "dim", "caption"), False, False, 0)
        else:
            inner.pack_start(label("Folder", "dim", "caption"), False, False, 0)
        b = button("Scan", "system-search-symbolic", "accent", "small", "pill", cb=lambda: self.start_scan(path))
        b.set_halign(Gtk.Align.START)
        inner.pack_start(b, False, False, 2)
        c.pack_start(inner, True, True, 0)
        return c

    def pick_folder(self):
        dlg = Gtk.FileChooserNative.new("Choose a folder to scan", self, Gtk.FileChooserAction.SELECT_FOLDER,
                                        "Scan", None)
        if dlg.run() == Gtk.ResponseType.ACCEPT:
            self.start_scan(dlg.get_filename())

    # ── scanning ──
    def _build_scanning(self):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14)
        box.set_valign(Gtk.Align.CENTER)
        box.set_halign(Gtk.Align.CENTER)
        self.spin = Gtk.Spinner()
        self.spin.set_size_request(48, 48)
        box.pack_start(self.spin, False, False, 0)
        self.scan_title = label("Scanning…", "title-2", xalign=0.5, ellipsize=True)
        self.scan_title.set_max_width_chars(50)
        box.pack_start(self.scan_title, False, False, 0)
        self.scan_stats = label("", "dim", "numeric", xalign=0.5)
        box.pack_start(self.scan_stats, False, False, 0)
        self.scan_path = label("", "faint", "small", "mono", xalign=0.5, ellipsize=True)
        self.scan_path.set_max_width_chars(80)
        self.scan_path.set_ellipsize(Pango.EllipsizeMode.MIDDLE)
        box.pack_start(self.scan_path, False, False, 0)
        b = button("Cancel", None, "pill", cb=self._cancel_scan_home)
        b.set_halign(Gtk.Align.CENTER)
        box.pack_start(b, False, False, 6)
        return box

    def start_scan(self, path):
        self._cancel_scan()
        self.scanner = Scanner(path, one_fs=self.m.s("one_fs"), skip=self.m.s("skip"))
        threading.Thread(target=self.scanner.run, daemon=True).start()
        self.scan_title.set_text(f"Scanning {path.replace(os.path.expanduser('~'), '~')}")
        self.spin.start()
        self.stack.set_visible_child_name("scanning")
        GLib.timeout_add(120, self._poll)

    def _poll(self):
        s = self.scanner
        if s is None:
            return False
        rate = s.files / max(0.1, time.monotonic() - s.started)
        self.scan_stats.set_text(f"{s.files:,} files · {s.dirs:,} folders · {human_size(s.bytes)} · "
                                 f"{rate:,.0f} files/s")
        self.scan_path.set_text(s.current.replace(os.path.expanduser("~"), "~"))
        if not s.done:
            return True
        self.spin.stop()
        if s.cancelled:
            return False
        if s.error or s.root is None:
            self.m.osd("Couldn't scan", s.error or "", icon="dialog-warning-symbolic", gradient="orange")
            self.stack.set_visible_child_name("home")
            return False
        self.show_results(s)
        return False

    def _cancel_scan(self):
        if self.scanner is not None and not self.scanner.done:
            self.scanner.cancelled = True

    def _cancel_scan_home(self):
        self._cancel_scan()
        self.stack.set_visible_child_name("home")

    # ── results ──
    def _build_results(self):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        box.set_margin_start(22)
        box.set_margin_end(22)
        box.set_margin_bottom(18)
        nav = Gtk.Box(spacing=8)
        nav.pack_start(button(None, "go-home-symbolic", "flat", "circular", tooltip="Choose another location",
                              cb=lambda: (self.refresh_home(), self.stack.set_visible_child_name("home"))), False, False, 0)
        nav.pack_start(button(None, "go-up-symbolic", "flat", "circular", tooltip="Up (Backspace)", cb=self.go_up),
                       False, False, 0)
        self.crumbs = Gtk.Box(spacing=2)
        nav.pack_start(self.crumbs, True, True, 0)
        self.tabs = Segmented([("explore", "Explore"), ("largest", "Largest files"), ("old", "Old files"),
                               ("junk", "Suggestions"), ("dupes", "Duplicates")], "explore", self._tab)
        nav.pack_end(button(None, "view-refresh-symbolic", "flat", "circular", tooltip="Scan again",
                            cb=lambda: self.start_scan(self.scanner.root_path)), False, False, 0)
        nav.pack_end(self.tabs, False, False, 0)
        box.pack_start(nav, False, False, 0)
        self.rstack = Gtk.Stack()
        self.rstack.set_transition_type(Gtk.StackTransitionType.CROSSFADE)
        # explore
        ex = Gtk.Box(spacing=18)
        left = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        self.sun = Sunburst(self)
        left.pack_start(self.sun, True, True, 0)
        self.typebar = Gtk.DrawingArea()
        self.typebar.set_size_request(-1, 12)
        self.typebar.connect("draw", self._draw_types)
        left.pack_start(self.typebar, False, False, 0)
        self.legend = Gtk.FlowBox()
        self.legend.set_selection_mode(Gtk.SelectionMode.NONE)
        self.legend.set_max_children_per_line(4)
        left.pack_start(self.legend, False, False, 0)
        ex.pack_start(left, False, False, 0)
        right = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.summary = label("", "dim", "caption", ellipsize=True)
        right.pack_start(self.summary, False, False, 0)
        lc = Gtk.Box()
        lc.get_style_context().add_class("card")
        self.list = Gtk.ListBox()
        self.list.set_selection_mode(Gtk.SelectionMode.NONE)
        self.list.connect("row-activated", lambda _l, r: self._row_activated(r))
        lc.pack_start(scrolled(self.list), True, True, 0)
        right.pack_start(lc, True, True, 0)
        ex.pack_start(right, True, True, 0)
        self.rstack.add_named(ex, "explore")
        for key in ("largest", "old", "junk", "dupes"):
            page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
            setattr(self, f"page_{key}", page)
            self.rstack.add_named(page, key)
        box.pack_start(self.rstack, True, True, 0)
        # action bar
        self.actionbar = Gtk.Box(spacing=8)
        self.sel_label = label("", "heading")
        self.actionbar.pack_start(self.sel_label, False, False, 0)
        self.actionbar.pack_end(button("Delete…", "edit-delete-symbolic", "destructive", "small", "pill",
                                       tooltip="Delete permanently", cb=self.delete_selected), False, False, 0)
        self.actionbar.pack_end(button("Move to Trash", "user-trash-symbolic", "accent", "small", "pill",
                                       cb=self.trash_selected), False, False, 0)
        self.actionbar.pack_end(button("Clear selection", None, "flat", "small", cb=self.clear_selection), False, False, 0)
        self.actionbar.set_no_show_all(True)
        box.pack_start(self.actionbar, False, False, 0)
        return box

    def show_results(self, s):
        self.selected.clear()
        self.update_actionbar()
        self.stack.set_visible_child_name("results")
        self.tabs.set_value("explore")
        self.rstack.set_visible_child_name("explore")
        self.navigate(s.root)
        took = time.monotonic() - s.started
        self.m.osd("Scan complete", f"{human_size(s.root.size)} in {s.files:,} files · {took:.1f}s",
                   icon="emblem-ok-symbolic")

    def _tab(self, key):
        self.rstack.set_visible_child_name(key)
        builder = getattr(self, f"_fill_{key}", None)
        if builder:
            builder()

    def navigate(self, node):
        self.node = node
        self.sun.set_node(node)
        self.typebar.queue_draw()
        self._fill_list()
        self._fill_crumbs()
        self._fill_legend()

    def go_up(self):
        if self.node is not None and self.node.parent is not None:
            self.navigate(self.node.parent)

    def select_node(self, node):
        self.toggle_select(node, node not in self.selected)

    def hovered(self, node):
        if node is None:
            self.summary.set_text(self._summary_text())
        else:
            pct = node.size * 100 / max(1, self.node.size)
            self.summary.set_text(f"{node.name} · {human_size(node.size)} · {pct:.1f}% · "
                                  f"{node.count:,} item{'s' if node.count != 1 else ''}")

    def _summary_text(self):
        n = self.node
        return f"{human_size(n.size)} · {n.count:,} files · {len(n.children or []):,} items here"

    def _fill_crumbs(self):
        for ch in self.crumbs.get_children():
            self.crumbs.remove(ch)
        chain, n = [], self.node
        while n is not None:
            chain.append(n)
            n = n.parent
        chain.reverse()
        if len(chain) > 6:
            chain = chain[:1] + [None] + chain[-4:]
        for i, n in enumerate(chain):
            if i:
                self.crumbs.pack_start(label("›", "faint"), False, False, 0)
            if n is None:
                self.crumbs.pack_start(label("…", "faint"), False, False, 0)
                continue
            text = n.name.replace(os.path.expanduser("~"), "~") if n.parent is None else n.name
            if n.parent is None and len(text) > 28:
                text = "…/" + os.path.basename(text.rstrip("/"))
            b = button(text, None, "flat", "small", cb=lambda n=n: self.navigate(n))
            lab = b.get_child()
            if isinstance(lab, Gtk.Label):
                lab.set_ellipsize(Pango.EllipsizeMode.MIDDLE)
                lab.set_max_width_chars(22)
            b.set_tooltip_text(n.path)
            if n is self.node:
                b.get_style_context().add_class("dim")
            self.crumbs.pack_start(b, False, False, 0)
        self.crumbs.show_all()
        self.summary.set_text(self._summary_text())

    def _types(self, node):
        acc = collections.Counter()
        stack = [node]
        while stack:
            n = stack.pop()
            if n.is_dir:
                stack.extend(n.children)
            else:
                acc[category(n.name) if not n.merged else "Other"] += n.size
        return acc

    def _draw_types(self, _w, cr):
        if self.node is None:
            return
        a = self.typebar.get_allocation()
        acc = self._types(self.node)
        total = max(1, sum(acc.values()))
        x = 0
        glass.rounded_rect(cr, 0, 0, a.width, a.height, a.height / 2)
        cr.clip()
        for cat in list(CATEGORIES) + ["Other"]:
            w = a.width * acc.get(cat, 0) / total
            if w <= 0:
                continue
            cr.rectangle(x, 0, w + 0.5, a.height)
            cr.set_source_rgb(*(CATEGORIES[cat][1] if cat in CATEGORIES else OTHER_COLOR))
            cr.fill()
            x += w
        self._type_acc = acc

    def _fill_legend(self):
        for ch in self.legend.get_children():
            self.legend.remove(ch)
        acc = self._types(self.node)
        for cat in list(CATEGORIES) + ["Other"]:
            if not acc.get(cat):
                continue
            b = Gtk.Box(spacing=5)
            dot = Gtk.DrawingArea()
            dot.set_size_request(9, 9)
            dot.set_valign(Gtk.Align.CENTER)
            col = CATEGORIES[cat][1] if cat in CATEGORIES else OTHER_COLOR
            dot.connect("draw", lambda _w, cr, col=col: (cr.arc(4.5, 4.5, 4.5, 0, 6.3), cr.set_source_rgb(*col), cr.fill()))
            b.pack_start(dot, False, False, 0)
            b.pack_start(label(f"{cat} {human_size(acc[cat])}", "caption", "dim"), False, False, 0)
            self.legend.add(b)
        self.legend.show_all()

    def _fill_list(self):
        for ch in self.list.get_children():
            self.list.remove(ch)
        kids = self.node.sorted_children()
        total = max(1, self.node.size)
        for i, ch in enumerate(kids[:500]):
            self.list.add(self._node_row(ch, ch.size / total, i))
        if not kids:
            r = Gtk.ListBoxRow()
            r.add(label("This folder is empty", "dim", xalign=0.5))
            self.list.add(r)
        self.list.show_all()

    def _node_row(self, n, frac, idx=0):
        r = Gtk.ListBoxRow()
        r.get_style_context().add_class("item")
        r.node = n
        b = Gtk.Box(spacing=10)
        b.set_margin_top(4)
        b.set_margin_bottom(4)
        cb = Gtk.CheckButton()
        cb.set_active(n in self.selected)
        cb.set_sensitive(not n.merged)
        cb.connect("toggled", lambda c: self.toggle_select(n, c.get_active(), refresh=False))
        r.check = cb
        b.pack_start(cb, False, False, 0)
        icon = "folder-symbolic" if n.is_dir else (CATEGORIES.get(category(n.name), ("text-x-generic-symbolic",))[0])
        b.pack_start(glass.icon_image(icon, 18, "dim"), False, False, 0)
        name = label(n.name, ellipsize=True)
        name.set_ellipsize(Pango.EllipsizeMode.MIDDLE)
        b.pack_start(name, True, True, 0)
        if n.is_dir:
            b.pack_start(label(f"{n.count:,} files", "faint", "small"), False, False, 0)
        elif n.mtime:
            age = (time.time() - n.mtime) / 86400
            b.pack_start(label("today" if age < 1 else f"{int(age)}d ago" if age < 60 else
                               f"{int(age / 30)}mo ago" if age < 730 else f"{int(age / 365)}y ago", "faint", "small"),
                         False, False, 0)
        col = glass.THEME.accent if n.is_dir else (CATEGORIES[category(n.name)][1] if category(n.name) in CATEGORIES
                                                    else OTHER_COLOR)
        b.pack_start(SizeBar(frac, col), False, False, 0)
        pct = label(f"{frac * 100:4.1f}%", "faint", "small", "numeric")
        pct.set_width_chars(6)
        b.pack_start(pct, False, False, 0)
        sz = label(human_size(n.size), "numeric", "heading")
        sz.set_width_chars(9)
        sz.set_xalign(1)
        b.pack_start(sz, False, False, 0)
        more = button(None, "view-more-symbolic", "flat", "circular", "dim")
        more.connect("button-press-event", lambda w, e, n=n: (self.context_menu(n, e), True)[1])
        more.connect("clicked", lambda w, n=n: self.context_menu(n, None, w))
        b.pack_start(more, False, False, 0)
        r.add(b)
        return r

    def _row_activated(self, r):
        n = getattr(r, "node", None)
        if n is None:
            return
        if n.is_dir:
            self.navigate(n)
        elif not n.merged:
            r.check.set_active(not r.check.get_active())

    def context_menu(self, n, event, widget=None):
        menu = Gtk.Menu()
        items = []
        if n.is_dir:
            items.append(("Open in File Cleaner", lambda: self.navigate(n)))
        if not n.merged:
            items += [("Open", lambda: util.open_path(n.path)), ("Show in Files", lambda: util.reveal_path(n.path)),
                      ("Copy path", lambda: util.set_clipboard_text(n.path)),
                      (None, None),
                      ("Move to Trash", lambda: self._do_remove([n], trash=True))]
        for text, cb in items:
            if text is None:
                menu.append(Gtk.SeparatorMenuItem())
                continue
            it = Gtk.MenuItem(label=text)
            it.connect("activate", lambda _i, cb=cb: cb())
            menu.append(it)
        menu.show_all()
        menu.attach_to_widget(self, None)
        if event is not None:
            menu.popup_at_pointer(event)
        elif widget is not None:
            menu.popup_at_widget(widget, Gdk.Gravity.SOUTH_EAST, Gdk.Gravity.NORTH_EAST, None)

    # ── selection & removal ──
    def toggle_select(self, n, on, refresh=True):
        if n.merged:
            return
        (self.selected.add if on else self.selected.discard)(n)
        self.update_actionbar()
        if refresh:
            for r in self.list.get_children():
                if getattr(r, "node", None) is n:
                    r.check.set_active(on)

    def clear_selection(self):
        self.selected.clear()
        for r in self.list.get_children():
            if hasattr(r, "check"):
                r.check.set_active(False)
        self.update_actionbar()

    def update_actionbar(self):
        if self.selected:
            total = sum(n.size for n in self.selected)
            self.sel_label.set_text(f"{len(self.selected)} selected · {human_size(total)}")
            for ch in self.actionbar.get_children():
                ch.show_all()
            self.actionbar.show()
        else:
            self.actionbar.hide()

    def trash_selected(self):
        self._do_remove(list(self.selected), trash=True)

    def delete_selected(self):
        items = list(self.selected)
        if not items:
            return
        total = sum(n.size for n in items)
        dlg = Gtk.MessageDialog(transient_for=self, modal=True, message_type=Gtk.MessageType.WARNING,
                                buttons=Gtk.ButtonsType.NONE,
                                text=f"Permanently delete {len(items)} item{'s' if len(items) != 1 else ''}?")
        dlg.format_secondary_text(f"{human_size(total)} will be removed for good. This can't be undone, "
                                  "and the items won't go to the Trash.")
        dlg.add_button("Cancel", Gtk.ResponseType.CANCEL)
        dlg.add_button("Delete permanently", Gtk.ResponseType.OK).get_style_context().add_class("destructive-action")
        resp = dlg.run()
        dlg.destroy()
        if resp == Gtk.ResponseType.OK:
            self._do_remove(items, trash=False)

    def _do_remove(self, nodes, trash=True):
        def work():
            done, failed = [], []
            for n in nodes:
                p = n.path
                try:
                    if trash:
                        Gio.File.new_for_path(p).trash(None)
                    elif os.path.isdir(p) and not os.path.islink(p):
                        shutil.rmtree(p)
                    else:
                        os.unlink(p)
                    done.append(n)
                except (GLib.Error, OSError) as e:
                    failed.append((n, getattr(e, "message", None) or str(e)))
            return done, failed

        def finished(res, err):
            done, failed = res
            freed = sum(n.size for n in done)
            for n in done:
                remove_node(n)
                self.selected.discard(n)
            self.update_actionbar()
            if self.node is not None:
                self.navigate(self.node)
            if failed and trash:
                self.m.osd(f"{len(failed)} item{'s' if len(failed) != 1 else ''} couldn't go to the Trash",
                           failed[0][1][:100] + " — try Delete…", icon="dialog-warning-symbolic", gradient="orange")
            elif failed:
                self.m.osd("Some items couldn't be deleted", failed[0][1][:100], icon="dialog-warning-symbolic",
                           gradient="orange")
            if done:
                self.m.osd(f"{'Moved to Trash' if trash else 'Deleted'}: {human_size(freed)}",
                           f"{len(done)} item{'s' if len(done) != 1 else ''}", icon="user-trash-symbolic")
            vis = self.rstack.get_visible_child_name()
            if vis != "explore":
                self._tab(vis)
        util.run_async(work, finished)

    # ── secondary tabs ──
    def _file_list_page(self, page, entries, empty, subtitle):
        for ch in page.get_children():
            page.remove(ch)
        page.pack_start(label(subtitle, "dim", "caption"), False, False, 0)
        lb = Gtk.ListBox()
        lb.set_selection_mode(Gtk.SelectionMode.NONE)
        nodes = []
        for size, path, mtime in entries:
            n = self._find_node(path)
            if n is not None:
                nodes.append(n)
        maxs = max((n.size for n in nodes), default=1)
        for n in nodes:
            row = self._node_row(n, n.size / maxs)
            sub = n.parent.path.replace(os.path.expanduser("~"), "~") if n.parent else ""
            row.set_tooltip_text(sub)
            lb.add(row)
        if not nodes:
            lb.add(label(empty, "dim", xalign=0.5))
        c = Gtk.Box()
        c.get_style_context().add_class("card")
        c.pack_start(scrolled(lb), True, True, 0)
        page.pack_start(c, True, True, 0)
        page.show_all()

    def _find_node(self, path):
        root = self.scanner.root
        rel = os.path.relpath(path, root.path)
        n = root
        for part in rel.split(os.sep):
            nxt = next((c for c in n.children or [] if c.name == part), None)
            if nxt is None:
                return None
            n = nxt
        return n

    def _fill_largest(self):
        entries = sorted(self.scanner.largest, reverse=True)[:100]
        self._file_list_page(self.page_largest, entries, "No files over 1 MB",
                             "The 100 biggest files in this scan. Tick the ones you don't need.")

    def _fill_old(self):
        entries = sorted(self.scanner.old, reverse=True)[:100]
        self._file_list_page(self.page_old, entries, "No large files older than a year",
                             "Big files nobody has changed in over a year.")

    def _fill_junk(self):
        page = self.page_junk
        for ch in page.get_children():
            page.remove(ch)
        hb = Gtk.Box(spacing=8)
        sp = Gtk.Spinner()
        sp.start()
        hb.pack_start(sp, False, False, 0)
        hb.pack_start(label("Looking for things you can safely clean up…", "dim"), False, False, 0)
        page.pack_start(hb, False, False, 0)
        page.show_all()
        util.run_async(self.m.suggestions, lambda res, err: self._show_suggestions(page, res or [],
                                                                                  self.scanner.junk if self.scanner else []))

    def _show_suggestions(self, page, sugg, junk):
        for ch in page.get_children():
            page.remove(ch)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        rows = []
        for s in sugg:
            ctl = Gtk.Box(spacing=6)
            if s.get("command"):
                ctl.pack_start(button("Copy command", "edit-copy-symbolic", "small",
                                      tooltip=s["command"], cb=lambda c=s["command"]: (
                                          util.set_clipboard_text(c), self.m.osd("Command copied", c,
                                                                                 icon="utilities-terminal-symbolic"))),
                               False, False, 0)
            if s.get("action"):
                ctl.pack_start(button(s.get("action_label", "Clean"), "user-trash-symbolic", "accent", "small",
                                      cb=lambda s=s: self._run_suggestion(s)), False, False, 0)
            if s.get("open"):
                ctl.pack_start(button(None, "folder-open-symbolic", "small", tooltip="Open",
                                      cb=lambda p=s["open"]: util.open_path(p)), False, False, 0)
            r = Gtk.Box(spacing=12)
            r.get_style_context().add_class("card-row")
            r.pack_start(AppIcon(s["icon"], s.get("gradient", "graphite"), 34), False, False, 0)
            t = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
            t.set_valign(Gtk.Align.CENTER)
            head = Gtk.Box(spacing=8)
            head.pack_start(label(s["title"], "heading"), False, False, 0)
            if s.get("size"):
                head.pack_start(label(human_size(s["size"]), "badge", "orange" if s["size"] > 1e9 else "grey"),
                                False, False, 0)
            t.pack_start(head, False, False, 0)
            t.pack_start(label(s["desc"], "dim", "caption", wrap=True), False, False, 0)
            r.pack_start(t, True, True, 0)
            ctl.set_valign(Gtk.Align.CENTER)
            r.pack_end(ctl, False, False, 0)
            rows.append(r)
        if rows:
            box.pack_start(glass.card(*rows), False, False, 0)
        if junk:
            box.pack_start(label("DEVELOPER LEFTOVERS IN THIS SCAN", "section"), False, False, 6)
            lb = Gtk.ListBox()
            lb.set_selection_mode(Gtk.SelectionMode.NONE)
            maxs = max(n.size for n, _ in junk)
            for n, what in sorted(junk, key=lambda j: -j[0].size)[:80]:
                if n.parent is None or n not in (n.parent.children or []):
                    continue
                row = self._node_row(n, n.size / maxs)
                row.set_tooltip_text(f"{what} · {n.path}")
                lb.add(row)
            c = Gtk.Box()
            c.get_style_context().add_class("card")
            c.pack_start(lb, True, True, 0)
            box.pack_start(c, False, False, 0)
            box.pack_start(label("These can be rebuilt (npm install, pip install, cargo build…). Tick and move "
                                 "them to the Trash.", "faint", "small", wrap=True), False, False, 0)
        page.pack_start(scrolled(box), True, True, 0)
        page.show_all()

    def _run_suggestion(self, s):
        def done(res, err):
            if err:
                self.m.osd("Couldn't clean", str(err), icon="dialog-warning-symbolic", gradient="orange")
            else:
                self.m.osd(s.get("done", "Cleaned"), human_size(res or 0) + " freed", icon="user-trash-symbolic")
            self._fill_junk()
        util.run_async(s["action"], done)

    def _fill_dupes(self):
        page = self.page_dupes
        for ch in page.get_children():
            page.remove(ch)
        info = label("Looking for identical files over 1 MB…", "dim")
        spin = Gtk.Spinner()
        spin.start()
        hb = Gtk.Box(spacing=8)
        hb.pack_start(spin, False, False, 0)
        hb.pack_start(info, False, False, 0)
        page.pack_start(hb, False, False, 0)
        page.show_all()
        root = self.scanner.root
        util.run_async(find_duplicates, lambda res, err: self._show_dupes(page, res or []), root)

    def _show_dupes(self, page, groups):
        for ch in page.get_children():
            page.remove(ch)
        wasted = sum(g[0].size * (len(g) - 1) for g in groups)
        page.pack_start(label(f"{len(groups)} sets of identical files · {human_size(wasted)} could be freed by "
                              "keeping one copy of each." if groups else "No duplicate files over 1 MB.",
                              "dim", "caption"), False, False, 0)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        for g in groups[:60]:
            g = sorted(g, key=lambda n: -n.mtime)
            lb = Gtk.ListBox()
            lb.set_selection_mode(Gtk.SelectionMode.NONE)
            hdr = Gtk.Box(spacing=8)
            hdr.set_margin_start(14)
            hdr.set_margin_end(10)
            hdr.set_margin_top(8)
            hdr.pack_start(label(f"{len(g)} × {g[0].name}", "heading", ellipsize=True), True, True, 0)
            hdr.pack_start(label(human_size(g[0].size) + " each", "badge", "grey"), False, False, 0)
            hdr.pack_end(button("Keep newest", None, "small", tooltip="Select every copy except the newest",
                                cb=lambda g=g: [self.toggle_select(n, True) for n in g[1:]] and self._show_dupes(page, groups)),
                         False, False, 0)
            for n in g:
                row = self._node_row(n, 1.0)
                row.set_tooltip_text(n.path)
                lb.add(row)
            c = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
            c.get_style_context().add_class("card")
            c.pack_start(hdr, False, False, 0)
            c.pack_start(lb, False, False, 0)
            box.pack_start(c, False, False, 0)
        page.pack_start(scrolled(box), True, True, 0)
        page.show_all()

    def show_suggestions_only(self):
        home = os.path.expanduser("~")
        if self.scanner is None or self.scanner.root is None:
            self.start_scan(home)
            GLib.timeout_add(200, self._after_then_tab)
        else:
            self.stack.set_visible_child_name("results")
            self.tabs.set_value("junk")
            self._tab("junk")

    def _after_then_tab(self):
        if self.scanner is None:
            return False
        if not self.scanner.done:
            return True
        if self.stack.get_visible_child_name() == "results":
            self.tabs.set_value("junk")
            self._tab("junk")
        return False


def find_duplicates(root, min_size=1_000_000):
    by_size = collections.defaultdict(list)
    stack = [root]
    while stack:
        n = stack.pop()
        if n.is_dir:
            stack.extend(n.children)
        elif not n.merged and n.size >= min_size:
            by_size[n.size].append(n)
    groups = []
    for size, nodes in by_size.items():
        if len(nodes) < 2:
            continue
        by_head = collections.defaultdict(list)
        for n in nodes:
            try:
                with open(n.path, "rb") as f:
                    by_head[hashlib.blake2b(f.read(65536), digest_size=16).digest()].append(n)
            except OSError:
                continue
        for same in by_head.values():
            if len(same) < 2:
                continue
            by_full = collections.defaultdict(list)
            for n in same:
                h = hashlib.blake2b(digest_size=20)
                try:
                    with open(n.path, "rb") as f:
                        for chunk in iter(lambda: f.read(1 << 20), b""):
                            h.update(chunk)
                except OSError:
                    continue
                by_full[h.digest()].append(n)
            groups += [g for g in by_full.values() if len(g) > 1]
    groups.sort(key=lambda g: -g[0].size * (len(g) - 1))
    return groups


class FileCleaner(Module):
    id = "file_cleaner"
    name = "File Cleaner"
    icon = "drive-harddisk-symbolic"
    gradient = "mint"
    summary = "See what fills your disk at a glance, then clean up safely."
    description = ("A visual disk-usage explorer. Scan a drive or folder, drill into the interactive sunburst, "
                   "and sort everything by size. Find the largest and oldest files, duplicates and developer "
                   "leftovers, and get cleanup suggestions for caches, Trash, logs and old snaps. Deleted items "
                   "go to the Trash first.")
    actions = [Action("open", "Open File Cleaner", "<Alt><Super>f")]
    needs_x11 = False

    def __init__(self, app):
        super().__init__(app)
        self.window = None

    def schema(self):
        return [Group("Scanning", [
            Switch("one_fs", "Stay on one drive", True, "Don't follow into other mounted drives while scanning."),
            Lines("skip", "Folders to skip", [], "One per line, e.g. ~/VirtualBox VMs.", height=60),
            Info("Hard links are counted once and sizes are what files really take on disk, like ncdu."),
        ])]

    def stop(self):
        if self.window is not None:
            self.window._cancel_scan()
            self.window.destroy()
            self.window = None

    def do_open(self, path=None, value=None, **_):
        path = path or value
        if self.window is None:
            self.window = CleanerWindow(self)
            self.window.connect("destroy", lambda *_: setattr(self, "window", None))
        if self.window.stack.get_visible_child_name() == "home":
            self.window.refresh_home()
        if not self.window.get_visible():
            self.window.fade_in()
        self.window.present()
        if path:
            self.window.start_scan(path)
        return True

    def locations(self):
        home = os.path.expanduser("~")
        out = []
        out.append(("Home", home, 0, 0, 0, "user-home-symbolic"))
        seen = set()
        try:
            with open("/proc/self/mounts") as f:
                mounts = [ln.split() for ln in f]
        except OSError:
            mounts = []
        for dev, mnt, fstype, *_ in mounts:
            mnt = mnt.replace("\\040", " ")
            if fstype not in ("ext4", "ext3", "btrfs", "xfs", "vfat", "exfat", "ntfs", "ntfs3", "fuseblk", "f2fs", "zfs"):
                continue
            if mnt.startswith(("/boot", "/snap", "/var/snap")) and mnt != "/":
                continue
            if dev in seen:
                continue
            seen.add(dev)
            try:
                u = shutil.disk_usage(mnt)
            except OSError:
                continue
            name = "System" if mnt == "/" else os.path.basename(mnt) or mnt
            out.append((name, mnt, u.total, u.used, u.free, "drive-harddisk-symbolic" if mnt == "/" else
                        "drive-removable-media-symbolic"))
        return out

    def suggestions(self):
        """Cleanup opportunities outside the scanned tree (runs on a worker thread)."""
        home = os.path.expanduser("~")
        out = []
        trash = os.path.join(home, ".local/share/Trash")
        ts = dir_size(trash) if os.path.isdir(trash) else 0
        if ts > 0:
            def empty_trash():
                for sub in ("files", "info", "expunged"):
                    d = os.path.join(trash, sub)
                    for n in os.listdir(d) if os.path.isdir(d) else []:
                        p = os.path.join(d, n)
                        if os.path.isdir(p) and not os.path.islink(p):
                            shutil.rmtree(p, ignore_errors=True)
                        else:
                            try:
                                os.unlink(p)
                            except OSError:
                                pass
                return ts
            out.append(dict(title="Empty the Trash", desc="Files you've already deleted still take up space.",
                            icon="user-trash-symbolic", gradient="graphite", size=ts, action=empty_trash,
                            action_label="Empty", done="Trash emptied", open=os.path.join(trash, "files")))
        cache = os.path.join(home, ".cache")
        if os.path.isdir(cache):
            parts = []
            for n in os.listdir(cache):
                p = os.path.join(cache, n)
                if n in ("glasstoys",):
                    continue
                s = dir_size(p) if os.path.isdir(p) and not os.path.islink(p) else 0
                if s:
                    parts.append((s, n, p))
            parts.sort(reverse=True)
            total = sum(p[0] for p in parts)
            if total > 50_000_000:
                top = ", ".join(f"{n} ({human_size(s)})" for s, n, _ in parts[:4])

                def clear_cache():
                    freed = 0
                    for s, n, p in parts:
                        if n in ("thumbnails", "pip", "yarn", "npm", "go-build", "mozilla", "google-chrome",
                                 "chromium", "BraveSoftware", "microsoft-edge", "typescript", "huggingface-temp",
                                 "electron", "vscode-cpptools", "JetBrains", "fontconfig", "mesa_shader_cache",
                                 "nvidia", "pnpm", "deno", "ms-playwright", "Homebrew", "spotify", "yay", "paru",
                                 "bazel", "node-gyp", "camoufox", "pypoetry", "uv", "puppeteer") or n.endswith("-cache"):
                            shutil.rmtree(p, ignore_errors=True)
                            freed += s
                    return freed
                out.append(dict(title="App caches", desc=f"Temporary files apps can download again. Biggest: {top}. "
                                "“Clear safe caches” removes browser, package-manager and build caches only.",
                                icon="folder-download-symbolic", gradient="orange", size=total, action=clear_cache,
                                action_label="Clear safe caches", done="Caches cleared", open=cache))
        dl = os.path.join(home, "Downloads")
        if os.path.isdir(dl):
            cutoff = time.time() - 90 * 86400
            old = 0
            for n in os.listdir(dl):
                p = os.path.join(dl, n)
                try:
                    st = os.lstat(p)
                except OSError:
                    continue
                if st.st_mtime < cutoff:
                    old += dir_size(p) if os.path.isdir(p) else st.st_blocks * 512
            if old > 100_000_000:
                out.append(dict(title="Old downloads", desc="Things in Downloads you haven't touched for 3 months. "
                                "Scan the Downloads folder to review them.", icon="folder-download-symbolic",
                                gradient="blue", size=old, open=dl))
        apt = "/var/cache/apt/archives"
        if os.path.isdir(apt):
            s = 0
            for n in os.listdir(apt):
                if n.endswith(".deb"):
                    try:
                        s += os.lstat(os.path.join(apt, n)).st_blocks * 512
                    except OSError:
                        pass
            if s > 20_000_000:
                out.append(dict(title="Downloaded system updates", desc="Installed .deb packages kept by APT. Needs "
                                "your password, so run the command in a terminal.", icon="system-software-install-symbolic",
                                gradient="purple", size=s, command="sudo apt clean"))
        jdir = "/var/log/journal"
        if os.path.isdir(jdir):
            s = dir_size(jdir)
            if s > 300_000_000:
                out.append(dict(title="System logs", desc="The system journal can be trimmed to its last 200 MB.",
                                icon="text-x-generic-symbolic", gradient="graphite", size=s,
                                command="sudo journalctl --vacuum-size=200M"))
        if shutil.which("snap"):
            try:
                p = subprocess.run(["snap", "list", "--all"], capture_output=True, text=True, timeout=10)
                old_revs = [ln.split() for ln in p.stdout.splitlines()[1:] if "disabled" in ln]
            except (OSError, subprocess.SubprocessError):
                old_revs = []
            if old_revs:
                size = 0
                for parts in old_revs:
                    f = f"/var/lib/snapd/snaps/{parts[0]}_{parts[2]}.snap"
                    try:
                        size += os.path.getsize(f)
                    except OSError:
                        pass
                cmd = "; ".join(f"sudo snap remove {parts[0]} --revision={parts[2]}" for parts in old_revs)
                out.append(dict(title=f"{len(old_revs)} old snap revisions", desc="Snap keeps previous versions of "
                                "each app. Removing them is safe.", icon="package-x-generic-symbolic", gradient="orange",
                                size=size, command=cmd))
        if shutil.which("flatpak"):
            out.append(dict(title="Unused Flatpak runtimes", desc="Runtimes no installed app needs any more.",
                            icon="package-x-generic-symbolic", gradient="blue", command="flatpak uninstall --unused"))
        if shutil.which("docker"):
            out.append(dict(title="Docker leftovers", desc="Stopped containers, dangling images and build cache.",
                            icon="package-x-generic-symbolic", gradient="cyan", command="docker system prune"))
        out.sort(key=lambda s: -(s.get("size") or 0))
        return out

    def status(self):
        du = shutil.disk_usage("/")
        return f"{human_size(du.free)} free on /"
