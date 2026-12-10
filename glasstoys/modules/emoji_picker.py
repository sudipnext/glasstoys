"""Emoji Picker: press Super+. anywhere, search or browse, and the emoji is typed into your app."""

import os
import time

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
gi.require_version("PangoCairo", "1.0")
from gi.repository import Gdk, GLib, Gtk, Pango, PangoCairo

from .. import capture, emoji_data, glass, util, wm
from ..config import DATA_DIR, atomic_write_json, load_json
from ..glass import button, label, scrolled
from .base import Action, Choice, Group, Info, Module, Number, Switch

RECENT_FILE = os.path.join(DATA_DIR, "emoji.json")
CELL = 42
COLS = 9
HEADER_H = 30
PREWARM_DELAY_MS = 1000


class EmojiGrid(Gtk.DrawingArea):
    """Fast grid: draws only visible cells instead of creating thousands of widgets."""

    def __init__(self, picker):
        super().__init__()
        self.p = picker
        self.sections = []        # [(title, [items])]; item = (text, name, emoji-or-None)
        self.layout_rows = []     # computed: ("header", title, y) / ("cell", item, x, y)
        self.cells = []
        self.sel = 0
        self.hover = None
        self.add_events(Gdk.EventMask.POINTER_MOTION_MASK | Gdk.EventMask.BUTTON_PRESS_MASK |
                        Gdk.EventMask.LEAVE_NOTIFY_MASK)
        self.connect("draw", self._draw)
        self.connect("motion-notify-event", self._motion)
        self.connect("button-press-event", self._click)
        self.connect("leave-notify-event", lambda *_: (setattr(self, "hover", None), self.p.show_name(None)))
        self.font = Pango.FontDescription.from_string("Noto Color Emoji, Sans 20px")
        self.text_font = Pango.FontDescription.from_string("Sans 11px")

    def set_sections(self, sections, keep=False):
        self.sections = sections
        self.cells = []
        rows = []
        y = 0
        for title, items in sections:
            if not items:
                continue
            if title:
                rows.append(("header", title, y))
                y += HEADER_H
            wide = any(len(it[0]) > 3 and it[2] is None for it in items)
            cols = 3 if wide else COLS
            cw = (COLS * CELL) / cols
            for i, it in enumerate(items):
                r, c = divmod(i, cols)
                self.cells.append((it, c * cw, y + r * CELL, cw, CELL))
            y += ((len(items) + cols - 1) // cols) * CELL + 6
        self.layout_rows = rows
        self.total_h = y
        self.set_size_request(COLS * CELL, max(1, y))
        if not keep:
            self.sel = 0
        self.queue_draw()
        self.p.show_name(self.cells[self.sel][0] if self.cells else None)

    def _draw(self, _w, cr):
        x1, y1, x2, y2 = cr.clip_extents()
        acc = glass.THEME.accent
        for kind, title, y in self.layout_rows:
            if y + HEADER_H < y1 or y > y2:
                continue
            layout = PangoCairo.create_layout(cr)
            layout.set_font_description(Pango.FontDescription.from_string("Sans Bold 10px"))
            layout.set_text(title.upper(), -1)
            cr.move_to(6, y + 10)
            cr.set_source_rgba(*glass.THEME.fg(), 0.55)
            PangoCairo.show_layout(cr, layout)
        for i, (it, x, y, w, h) in enumerate(self.cells):
            if y + h < y1 or y > y2:
                continue
            if i == self.sel or i == self.hover:
                glass.rounded_rect(cr, x + 2, y + 2, w - 4, h - 4, 10)
                cr.set_source_rgba(*acc, 0.35 if i == self.sel else 0.15)
                cr.fill()
            layout = PangoCairo.create_layout(cr)
            text = it[0]
            emoji_like = it[2] is not None or len(text) <= 2
            layout.set_font_description(self.font if emoji_like else self.text_font)
            layout.set_text(text, -1)
            tw, th = layout.get_pixel_size()
            cr.move_to(x + (w - tw) / 2, y + (h - th) / 2)
            cr.set_source_rgba(*glass.THEME.fg(), 1)
            PangoCairo.show_layout(cr, layout)

    def _hit(self, ex, ey):
        for i, (it, x, y, w, h) in enumerate(self.cells):
            if x <= ex < x + w and y <= ey < y + h:
                return i
        return None

    def _motion(self, _w, e):
        h = self._hit(e.x, e.y)
        if h != self.hover:
            self.hover = h
            self.queue_draw()
            self.p.show_name(self.cells[h][0] if h is not None else (self.cells[self.sel][0] if self.cells else None))

    def _click(self, _w, e):
        h = self._hit(e.x, e.y)
        if h is None:
            return
        self.sel = h
        if e.button == 3 and self.cells[h][0][2] is not None:
            self.p.tone_menu(self.cells[h][0][2], e)
            return
        self.p.choose(self.cells[h][0], keep_open=bool(e.state & Gdk.ModifierType.SHIFT_MASK))

    def move(self, d):
        if not self.cells:
            return
        cur_it, cx, cy, cw, ch = self.cells[self.sel]
        if d in (-1, 1):
            self.sel = max(0, min(len(self.cells) - 1, self.sel + d))
        else:
            # up/down: nearest cell in the next/previous row
            target_y = cy + (ch if d > 0 else -ch)
            best = None
            for i, (it, x, y, w, h) in enumerate(self.cells):
                if (d > 0 and y > cy) or (d < 0 and y < cy):
                    score = (abs(y - target_y), abs(x - cx))
                    if best is None or score < best[0]:
                        best = (score, i)
            if best:
                self.sel = best[1]
        self.queue_draw()
        self.p.scroll_to(self.cells[self.sel])
        self.p.show_name(self.cells[self.sel][0])

    def selected(self):
        return self.cells[self.sel][0] if self.cells else None


class Picker(glass.GlassWindow):
    def __init__(self, m):
        super().__init__(kind="popup", radius=24, shadow=30, header=False)
        self.m = m
        self.set_wmclass("glasstoys-emoji", "GlassToys")
        self.set_title("Emoji")
        self.set_keep_above(True)
        self.set_skip_taskbar_hint(True)
        self.set_skip_pager_hint(True)
        self.set_type_hint(Gdk.WindowTypeHint.DIALOG)
        self.target = None
        self.tab = "emoji"
        self._had_focus = False
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        for side in ("start", "end", "top", "bottom"):
            getattr(box, f"set_margin_{side}")(12)
        top = Gtk.Box(spacing=6)
        self.search = Gtk.SearchEntry(placeholder_text="Search emoji")
        self.search.get_style_context().add_class("search")
        self.search.connect("search-changed", lambda *_: self.refresh())
        self.search.connect("key-press-event", self._search_key)
        top.pack_start(self.search, True, True, 0)
        self.kinds = glass.Segmented([("emoji", "😀"), ("kaomoji", "(◕‿◕)"), ("symbols", "Ω")], "emoji", self.set_tab)
        top.pack_start(self.kinds, False, False, 0)
        box.pack_start(top, False, False, 0)
        self.cats = Gtk.Box(spacing=0)
        self.cat_buttons = []
        for gi_, icon in [(-1, "🕘")] + [(i, ic) for i, ic in enumerate(emoji_data.GROUP_ICONS) if ic]:
            b = Gtk.Button(label=icon)
            b.get_style_context().add_class("flat")
            b.get_style_context().add_class("emoji-btn")
            b.set_can_focus(False)
            b.set_tooltip_text("Recently used" if gi_ < 0 else emoji_data.GROUPS[gi_])
            b.connect("clicked", lambda _b, g=gi_: self.jump_to(g))
            self.cats.pack_start(b, True, True, 0)
            self.cat_buttons.append(b)
        box.pack_start(self.cats, False, False, 0)
        self.grid = EmojiGrid(self)
        self.scroller = scrolled(self.grid)
        self.scroller.set_size_request(COLS * CELL + 14, 300)
        box.pack_start(self.scroller, True, True, 0)
        foot = Gtk.Box(spacing=8)
        self.big = label("", xalign=0.5)
        self.big.set_size_request(34, -1)
        foot.pack_start(self.big, False, False, 0)
        self.name = label("", "dim", "caption", ellipsize=True)
        foot.pack_start(self.name, True, True, 0)
        self.tones = Gtk.Box(spacing=2)
        for i, t in enumerate(emoji_data.SKIN_TONES):
            b = Gtk.ToggleButton(label="✋" if t is None else "✋" + chr(t))
            b.get_style_context().add_class("flat")
            b.get_style_context().add_class("emoji-btn")
            b.set_can_focus(False)
            b.set_tooltip_text(["Default", "Light", "Medium-light", "Medium", "Medium-dark", "Dark"][i] + " skin tone")
            b.connect("toggled", self._tone_toggled, i)
            self.tones.pack_start(b, False, False, 0)
        foot.pack_end(self.tones, False, False, 0)
        box.pack_start(foot, False, False, 0)
        self.add(box)
        self.set_glass_size(COLS * CELL + 38, 470)
        self.connect("key-press-event", self._key)
        self.connect("focus-in-event", lambda *_: setattr(self, "_had_focus", True))
        self.connect("focus-out-event", self._focus_out)
        self.connect("delete-event", lambda *_: (self.close_picker(), True)[1])
        self._lock_tone = False
        self._sync_tone()

    def _sync_tone(self):
        self._lock_tone = True
        cur = int(self.m.s("skin_tone"))
        for i, b in enumerate(self.tones.get_children()):
            b.set_active(i == cur)
        self._lock_tone = False

    def _tone_toggled(self, b, i):
        if self._lock_tone:
            return
        self.m.set("skin_tone", i)
        self._sync_tone()
        self.refresh(keep=True)

    def open(self, target):
        self.target = target
        self.search.set_text("")
        self.refresh()
        self.outer.show_all()
        _m, nat = self.get_preferred_size()
        gw, gh = nat.width - 2 * self.margin, nat.height - 2 * self.margin
        px, py = capture.pointer_position()
        mon = capture.monitor_at(px, py)
        wa = mon["workarea"]
        if self.m.s("position") == "window" and target is not None:
            x0, y0, w0, h0 = wm.visible_rect(target, self.m.app.x11)
            x, y = x0 + (w0 - gw) // 2, y0 + (h0 - gh) // 2
        elif self.m.s("position") == "center":
            x, y = wa.x + (wa.width - gw) // 2, wa.y + (wa.height - gh) // 2
        else:
            x, y = px - gw // 2, py + 18
        x = min(max(wa.x + 8, x), wa.x + wa.width - gw - 8)
        y = min(max(wa.y + 8, y), wa.y + wa.height - gh - 8)
        self.capture_backdrop_around(x, y, gw, gh)
        self.move_glass(x, y)
        self._had_focus = False
        self.fade_in(dy=8, duration=180)
        glass.present_focused(self, self.m.app.startup_id)
        self.search.grab_focus()

    def close_picker(self, done=None):
        self.fade_out(done, duration=100)

    def _focus_out(self, *_):
        if self._had_focus:
            GLib.timeout_add(80, lambda: (not self.is_active() and self.get_visible() and self.close_picker(), False)[1])
        return False

    def set_tab(self, tab):
        self.tab = tab
        self.cats.set_visible(tab == "emoji")
        self.tones.set_visible(tab == "emoji")
        self.search.set_placeholder_text({"emoji": "Search emoji", "kaomoji": "Search kaomoji",
                                          "symbols": "Search symbols"}[tab])
        self.refresh()
        self.search.grab_focus()

    def _tone(self):
        return emoji_data.SKIN_TONES[int(self.m.s("skin_tone"))]

    def _item(self, e):
        return (e.render(self._tone()) if e.tone_slots else e.chars, e.name, e)

    def refresh(self, keep=False):
        q = self.search.get_text().strip()
        if self.tab == "kaomoji":
            items = [(k, "kaomoji", None) for k in emoji_data.KAOMOJI if not q or q in k]
            self.grid.set_sections([("Kaomoji", items)], keep)
            return
        if self.tab == "symbols":
            import unicodedata
            items = [(s, unicodedata.name(s[0], "symbol").lower(), None) for s in emoji_data.SYMBOLS]
            if q:
                items = [it for it in items if q.lower() in it[1] or q == it[0]]
            self.grid.set_sections([("Symbols", items)], keep)
            return
        if q:
            res = emoji_data.search(q)
            self.grid.set_sections([(f"{len(res)} result{'s' if len(res) != 1 else ''}", [self._item(e) for e in res])], keep)
            return
        sections = []
        recent = self.m.recent_items()
        if recent:
            sections.append(("Recently used", [self._item(e) for e in recent]))
        groups = {}
        for e in emoji_data.catalogue():
            groups.setdefault(e.group, []).append(self._item(e))
        for g in sorted(groups):
            if emoji_data.GROUPS[g]:
                sections.append((emoji_data.GROUPS[g], groups[g]))
        self.grid.set_sections(sections, keep)

    def jump_to(self, group):
        title = "Recently used" if group < 0 else emoji_data.GROUPS[group]
        if self.search.get_text():
            self.search.set_text("")
        for kind, t, y in self.grid.layout_rows:
            if t == title:
                self._animate_scroll(y)
                for i, (it, x, cy, w, h) in enumerate(self.grid.cells):
                    if cy >= y:
                        self.grid.sel = i
                        break
                self.grid.queue_draw()
                return

    def _animate_scroll(self, y):
        adj = self.scroller.get_vadjustment()
        start = adj.get_value()
        target = min(y, adj.get_upper() - adj.get_page_size())
        glass.animate(220, lambda t: adj.set_value(start + (target - start) * t))

    def scroll_to(self, cell):
        it, x, y, w, h = cell
        adj = self.scroller.get_vadjustment()
        if y < adj.get_value() + 4:
            adj.set_value(max(0, y - HEADER_H))
        elif y + h > adj.get_value() + adj.get_page_size():
            adj.set_value(y + h - adj.get_page_size())

    def show_name(self, item):
        if item is None:
            self.big.set_text("")
            self.name.set_text("")
            return
        self.big.set_markup(f"<span size='x-large'>{GLib.markup_escape_text(item[0])}</span>")
        self.name.set_text(item[1].capitalize() if item[2] is not None else item[1])

    def tone_menu(self, e, event):
        menu = Gtk.Menu()
        for t in emoji_data.SKIN_TONES:
            text = e.render(t) if e.tone_slots else e.chars
            it = Gtk.MenuItem(label=text)
            it.connect("activate", lambda _i, text=text: self.choose((text, e.name, e)))
            menu.append(it)
            if not e.tone_slots:
                break
        menu.show_all()
        menu.attach_to_widget(self, None)
        menu.popup_at_pointer(event)

    def _search_key(self, _w, ev):
        k = ev.keyval
        if k in (Gdk.KEY_Down, Gdk.KEY_Up):
            self.grid.move(COLS if k == Gdk.KEY_Down else -COLS)
            return True
        if k in (Gdk.KEY_Left, Gdk.KEY_Right) and (not self.search.get_text() or ev.state & Gdk.ModifierType.MOD1_MASK):
            self.grid.move(1 if k == Gdk.KEY_Right else -1)
            return True
        return False

    def _key(self, _w, ev):
        k = ev.keyval
        if k == Gdk.KEY_Escape:
            if self.search.get_text():
                self.search.set_text("")
            else:
                self.close_picker()
            return True
        if k in (Gdk.KEY_Return, Gdk.KEY_KP_Enter):
            it = self.grid.selected()
            if it is not None:
                self.choose(it, keep_open=bool(ev.state & Gdk.ModifierType.SHIFT_MASK))
            return True
        if k == Gdk.KEY_Tab:
            order = ["emoji", "kaomoji", "symbols"]
            nxt = order[(order.index(self.tab) + (-1 if ev.state & Gdk.ModifierType.SHIFT_MASK else 1)) % 3]
            self.kinds.set_value(nxt)
            self.set_tab(nxt)
            return True
        return False

    def choose(self, item, keep_open=False):
        text = item[0]
        if item[2] is not None:
            self.m.remember(item[2])
        if keep_open:
            self.m.insert(text, self.target, keep_open=True)
            self.m.osd(f"Inserted {text}", "Shift+Enter keeps the picker open", icon="face-smile-symbolic", timeout=700)
            return
        self.close_picker(lambda: self.m.insert(text, self.target))


class EmojiPicker(Module):
    id = "emoji_picker"
    name = "Emoji Picker"
    icon = "face-smile-symbolic"
    gradient = "yellow"
    summary = "Press Super+. anywhere to search and type emoji, kaomoji and symbols."
    description = ("A quick emoji panel like Windows' Win+. — search by name or keyword, browse by category, "
                   "pick a skin tone, and the emoji is typed straight into the app you were using. Kaomoji "
                   "and handy symbols are one Tab away. Your clipboard is left untouched.")
    actions = [Action("open", "Open the emoji picker", "<Super>period")]

    def __init__(self, app):
        super().__init__(app)
        self.picker = None
        self._prewarm = None
        self.state = load_json(RECENT_FILE, {"recent": {}})
        self.state.setdefault("recent", {})

    def schema(self):
        return [
            Group("Picker", [
                Choice("position", "Open", "pointer", options=[("pointer", "Next to the pointer"),
                                                                ("window", "Over the active window"),
                                                                ("center", "In the centre of the screen")]),
                Number("recent_count", "Recently used to show", 18, min=0, max=45, step=9),
                Switch("restore_clipboard", "Keep my clipboard", True,
                       "Put your clipboard back after typing the emoji."),
                Switch("copy_only", "Only copy, don't type", False),
            ]),
            Group("Keys", [Info("Type to search · arrows move · Enter types it · Shift+Enter types and keeps the "
                                "picker open · Tab switches emoji, kaomoji and symbols · right-click an emoji for "
                                "skin tones · Esc closes. In the Command Palette, start with “:” to search emoji.")]),
        ]

    def extra_defaults(self):
        return {"skin_tone": 0}

    def start(self):
        # Load the emoji table and build the (hidden) picker once the daemon is idle, so the
        # first Super+. doesn't pay for them.
        self._prewarm = util.IdleSteps([emoji_data.catalogue, self._build_picker, capture.warm_up],
                                       PREWARM_DELAY_MS)

    def _build_picker(self):
        if self.picker is None:
            self.picker = Picker(self)
            self.picker.refresh()
            self.picker.outer.show_all()
            self.picker.get_preferred_size()     # resolves CSS and fonts for the first open
            self.picker.realize()
        return self.picker

    def stop(self):
        if self._prewarm is not None:
            self._prewarm.cancel()
            self._prewarm = None
        if self.picker is not None:
            self.picker.destroy()
            self.picker = None

    def remember(self, e):
        r = self.state["recent"]
        cnt, _ = r.get(e.name, (0, 0))
        r[e.name] = (cnt + 1, time.time())
        if len(r) > 120:
            for k, _v in sorted(r.items(), key=lambda kv: kv[1][1])[:30]:
                r.pop(k, None)
        atomic_write_json(RECENT_FILE, self.state)

    def recent_items(self):
        n = int(self.s("recent_count"))
        if not n:
            return []
        by_name = {e.name: e for e in emoji_data.catalogue()}
        now = time.time()
        scored = sorted(self.state["recent"].items(),
                        key=lambda kv: -(kv[1][0] / (1 + (now - kv[1][1]) / 86400)))
        return [by_name[k] for k, _v in scored if k in by_name][:n]

    def insert(self, text, target, keep_open=False):
        cb = util.clipboard()
        old = cb.wait_for_text() if self.s("restore_clipboard") and not self.s("copy_only") else None
        util.set_clipboard_text(text)
        if self.s("copy_only"):
            self.osd(f"Copied {text}", icon=self.icon)
            return
        if target is not None:
            try:
                wm.activate(target)
            except Exception:
                pass
        x11 = self.app.x11
        xid = target.get_xid() if target is not None else None

        def paste():
            x11.paste(xid)
            if old is not None:
                GLib.timeout_add(400, lambda: (util.set_clipboard_text(old), False)[1])
            if keep_open and self.picker is not None:
                GLib.timeout_add(120, lambda: (glass.present_focused(self.picker), self.picker.search.grab_focus(), False)[2])
            return False
        GLib.timeout_add(110, paste)

    def do_open(self, **_):
        target = wm.active_window()
        if target is not None and target.get_pid() == os.getpid():
            target = None
        if self.picker is None:
            self.picker = Picker(self)
        elif self.picker.get_visible():
            self.picker.close_picker()
            return True
        self.picker.open(target)
        return True

    def launcher_items(self):
        return [("Emoji picker", "Search and type emoji", self.icon, self.do_open)]
