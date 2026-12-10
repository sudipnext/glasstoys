"""The GlassToys design system: theme, CSS, glass surfaces, motion and shared bits of UI.

Liquid Glass on X11: GTK can't blur what is behind a window, so every glass surface paints
its own backdrop. Transient popups capture and blur the screen just before they appear (real
frosted glass); long-lived windows use a blurred copy of the wallpaper, lined up with where
the window sits on screen. On top go a tint, a top sheen, a rim highlight and a soft shadow.
"""

import math
import time

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
import cairo
from gi.repository import Gdk, Gio, GLib, Gtk, Pango

from . import capture

# ───────────────────────────────────────────────────────────── colours ──


def hex_rgb(h):
    h = h.lstrip("#")
    if len(h) == 3:
        h = "".join(c * 2 for c in h)
    return tuple(int(h[i:i + 2], 16) / 255 for i in (0, 2, 4))


def rgb_hex(r, g, b):
    return "#{:02X}{:02X}{:02X}".format(*(max(0, min(255, round(c * 255))) for c in (r, g, b)))


def mix(a, b, t):
    return tuple(x + (y - x) * t for x, y in zip(a, b))


# Module icon gradients (top, bottom), echoing the iOS/macOS palette
GRADIENTS = {
    "blue": ("#5AC8FA", "#007AFF"), "indigo": ("#7D7AFF", "#4B44D6"), "purple": ("#DA8FFF", "#AF52DE"),
    "pink": ("#FF8FB1", "#FF2D55"), "red": ("#FF7A6B", "#E8382B"), "orange": ("#FFC56B", "#FF8A00"),
    "yellow": ("#FFE36B", "#F5B800"), "green": ("#7DE38D", "#28B446"), "mint": ("#7EF0DA", "#00B89F"),
    "teal": ("#6EDCF2", "#1E9EC2"), "cyan": ("#8BE9FF", "#32ADE6"), "graphite": ("#A8ADB8", "#5E636E"),
}


class Theme:
    def __init__(self, config):
        self.config = config
        self.iface = None
        try:
            self.iface = Gio.Settings.new("org.gnome.desktop.interface")
        except Exception:
            pass
        self.provider = Gtk.CssProvider()
        self.on_change = []
        self.refresh(apply=False)

    @property
    def dark(self):
        mode = self.config.get("general", "theme")
        if mode in ("dark", "light"):
            return mode == "dark"
        if self.iface is not None:
            try:
                if self.iface.get_string("color-scheme") == "prefer-dark":
                    return True
                if "dark" in self.iface.get_string("gtk-theme").lower():
                    return True
                return False
            except Exception:
                pass
        return True

    @property
    def accent(self):
        try:
            return hex_rgb(self.config.get("general", "accent") or "#0A84FF")
        except ValueError:
            return hex_rgb("#0A84FF")

    @property
    def animations(self):
        return bool(self.config.get("general", "animations"))

    def tint(self, kind="app"):
        """(r, g, b, a) glass tint for a surface kind."""
        t = float(self.config.get("general", "transparency"))
        if self.config.get("general", "reduce_transparency"):
            t = 0.94
        if self.dark:
            base = (0.09, 0.10, 0.13) if kind != "popup" else (0.08, 0.085, 0.11)
            return (*base, 0.30 + 0.62 * t)
        base = (0.97, 0.97, 0.985)
        return (*base, 0.34 + 0.58 * t)

    def fg(self):
        return (0.96, 0.965, 0.98) if self.dark else (0.11, 0.11, 0.12)

    def refresh(self, apply=True):
        css = self.css()
        self.provider.load_from_data(css.encode())
        if apply:
            for cb in list(self.on_change):
                try:
                    cb()
                except Exception as e:
                    print("theme listener error:", e, flush=True)

    def install(self):
        Gtk.StyleContext.add_provider_for_screen(Gdk.Screen.get_default(), self.provider,
                                                 Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION + 10)
        if self.iface is not None:
            self.iface.connect("changed::color-scheme", lambda *_: self.refresh())
        settings = Gtk.Settings.get_default()
        if settings is not None:
            settings.set_property("gtk-application-prefer-dark-theme", self.dark)

    def css(self):
        a = self.accent
        acc = rgb_hex(*a)
        acc_hi = rgb_hex(*mix(a, (1, 1, 1), 0.18))
        acc_lo = rgb_hex(*mix(a, (0, 0, 0), 0.12))
        if self.dark:
            p = dict(fg="#F5F6FA", dim="rgba(235,237,245,0.62)", faint="rgba(235,237,245,0.36)",
                     card="rgba(255,255,255,0.055)", card_border="rgba(255,255,255,0.10)",
                     card_hi="rgba(255,255,255,0.075)", hover="rgba(255,255,255,0.09)",
                     press="rgba(255,255,255,0.14)", input="rgba(0,0,0,0.22)",
                     btn="rgba(255,255,255,0.10)", btn_hover="rgba(255,255,255,0.16)",
                     btn_border="rgba(255,255,255,0.13)", sheen="rgba(255,255,255,0.16)",
                     off="rgba(120,120,128,0.36)", shadow="rgba(0,0,0,0.45)", menu="#24262D",
                     sel=f"alpha({acc}, 0.30)", sep="rgba(255,255,255,0.08)")
        else:
            p = dict(fg="#1C1C1E", dim="rgba(40,40,52,0.62)", faint="rgba(40,40,52,0.38)",
                     card="rgba(255,255,255,0.50)", card_border="rgba(0,0,0,0.07)",
                     card_hi="rgba(255,255,255,0.68)", hover="rgba(0,0,0,0.05)",
                     press="rgba(0,0,0,0.09)", input="rgba(255,255,255,0.65)",
                     btn="rgba(255,255,255,0.72)", btn_hover="rgba(255,255,255,0.92)",
                     btn_border="rgba(0,0,0,0.09)", sheen="rgba(255,255,255,0.7)",
                     off="rgba(120,120,128,0.24)", shadow="rgba(0,0,0,0.16)", menu="#FAFAFC",
                     sel=f"alpha({acc}, 0.20)", sep="rgba(0,0,0,0.07)")
        defs = "\n".join(f"@define-color gt_{k} {v};" for k, v in p.items())
        return defs + f"""
@define-color gt_accent {acc};
@define-color gt_accent_hi {acc_hi};
@define-color gt_accent_lo {acc_lo};
@define-color gt_danger #FF453A;
@define-color gt_success #30D158;
@define-color gt_warning #FFB340;
""" + CSS


CSS = r"""
/* ── surfaces ─────────────────────────────────────────────── */
.glasstoys, .glasstoys.background { background-color: transparent; background-image: none; color: @gt_fg; }
.glasstoys label { color: @gt_fg; text-shadow: none; }
.glasstoys label.dim, .glasstoys .dim { color: @gt_dim; }
.glasstoys label.faint, .glasstoys .faint { color: @gt_faint; }
.glasstoys label.accent-text { color: @gt_accent; }
.glasstoys label.danger-text { color: @gt_danger; }
.glasstoys label.success-text { color: @gt_success; }
.glasstoys label.warning-text { color: @gt_warning; }
.glasstoys .title-0 { font-size: 34px; font-weight: 800; letter-spacing: -0.6px; }
.glasstoys .title-1 { font-size: 26px; font-weight: 800; letter-spacing: -0.4px; }
.glasstoys .title-2 { font-size: 19px; font-weight: 700; letter-spacing: -0.2px; }
.glasstoys .title-3 { font-size: 15px; font-weight: 700; }
.glasstoys .heading { font-weight: 700; }
.glasstoys .caption { font-size: 11.5px; }
.glasstoys .small { font-size: 10.5px; }
.glasstoys .section { font-size: 11px; font-weight: 700; letter-spacing: 0.8px; color: @gt_dim; }
.glasstoys .mono { font-family: monospace; }
.glasstoys .numeric { font-feature-settings: "tnum"; }

.glasstoys .card { background-color: @gt_card; border: 1px solid @gt_card_border; border-radius: 16px;
    box-shadow: inset 0 1px @gt_sheen; }
.glasstoys .card.flat { box-shadow: none; }
.glasstoys .card.inset { background-color: @gt_input; box-shadow: none; }
.glasstoys .card-row { padding: 12px 16px; min-height: 28px; }
.glasstoys .separator-line { background-color: @gt_sep; min-height: 1px; min-width: 1px; }
.glasstoys .sidebar { background-color: alpha(@gt_input, 0.55); border-right: 1px solid @gt_sep; }
.glasstoys .hero { padding: 6px 0 4px 0; }

/* ── buttons ──────────────────────────────────────────────── */
.glasstoys button { background-image: none; background-color: @gt_btn; border: 1px solid @gt_btn_border;
    border-radius: 11px; padding: 6px 14px; color: @gt_fg; text-shadow: none; -gtk-icon-shadow: none;
    box-shadow: inset 0 1px @gt_sheen, 0 1px 2px alpha(black, 0.18); outline-color: transparent;
    transition: background-color 160ms cubic-bezier(0.2, 0.8, 0.2, 1), box-shadow 160ms ease; }
.glasstoys button label { color: @gt_fg; }
.glasstoys button:hover { background-color: @gt_btn_hover; }
.glasstoys button:active, .glasstoys button:checked { background-color: @gt_press; box-shadow: inset 0 1px 2px alpha(black, 0.2); }
.glasstoys button:disabled { opacity: 0.45; }
.glasstoys button.accent { background-image: linear-gradient(to bottom, @gt_accent_hi, @gt_accent);
    border-color: @gt_accent_lo; box-shadow: inset 0 1px alpha(white, 0.35), 0 2px 8px alpha(@gt_accent, 0.35); }
.glasstoys button.accent label, .glasstoys button.accent image { color: white; font-weight: 700; }
.glasstoys button.accent:hover { background-image: linear-gradient(to bottom, shade(@gt_accent_hi, 1.06), shade(@gt_accent, 1.06)); }
.glasstoys button.destructive { background-image: none; background-color: alpha(@gt_danger, 0.16); border-color: alpha(@gt_danger, 0.35); }
.glasstoys button.destructive label, .glasstoys button.destructive image { color: @gt_danger; font-weight: 700; }
.glasstoys button.destructive:hover { background-color: alpha(@gt_danger, 0.26); }
.glasstoys button.flat { background-color: transparent; border-color: transparent; box-shadow: none; }
.glasstoys button.flat:hover { background-color: @gt_hover; }
.glasstoys button.flat:active, .glasstoys button.flat:checked { background-color: @gt_press; }
.glasstoys button.pill { border-radius: 999px; padding: 6px 18px; }
.glasstoys button.circular { border-radius: 999px; padding: 6px; min-width: 18px; min-height: 18px; }
.glasstoys button.small { padding: 3px 10px; font-size: 12px; border-radius: 8px; }
.glasstoys button.icon { padding: 6px; min-width: 20px; min-height: 20px; }
.glasstoys button image { color: @gt_fg; -gtk-icon-shadow: none; }
.glasstoys button.dim image, .glasstoys button.dim label { color: @gt_dim; }
.glasstoys button.tile { border-radius: 18px; padding: 14px; background-color: @gt_card; border-color: @gt_card_border; }
.glasstoys button.tile:hover { background-color: @gt_card_hi; }
.glasstoys button.link { background-color: transparent; border-color: transparent; box-shadow: none; padding: 2px 4px; }
.glasstoys button.link label { color: @gt_accent; }

/* traffic lights */
.glasstoys button.tl { min-width: 13px; min-height: 13px; padding: 0; margin: 0; border-radius: 999px; border: none;
    box-shadow: inset 0 0 0 1px alpha(black, 0.18); background-image: none; }
.glasstoys button.tl image { color: transparent; }
.glasstoys .tl-box:hover button.tl image { color: alpha(black, 0.55); }
.glasstoys button.tl.close { background-color: #FF5F57; }
.glasstoys button.tl.min { background-color: #FEBC2E; }
.glasstoys button.tl.max { background-color: #28C840; }
.glasstoys button.tl:active { box-shadow: inset 0 0 0 20px alpha(black, 0.2); }

/* segmented control */
.glasstoys .segmented { background-color: @gt_input; border-radius: 11px; padding: 2px; border: 1px solid @gt_card_border; }
.glasstoys .segmented button { background-color: transparent; border-color: transparent; box-shadow: none; border-radius: 9px; padding: 4px 12px; }
.glasstoys .segmented button:checked { background-color: @gt_btn_hover; box-shadow: 0 1px 3px alpha(black, 0.25), inset 0 1px @gt_sheen; }
.glasstoys .segmented button:checked label { font-weight: 700; }

/* ── inputs ───────────────────────────────────────────────── */
.glasstoys entry, .glasstoys spinbutton { background-color: @gt_input; background-image: none; color: @gt_fg;
    border: 1px solid @gt_card_border; border-radius: 10px; padding: 5px 10px; caret-color: @gt_accent;
    box-shadow: inset 0 1px 2px alpha(black, 0.12); min-height: 22px; }
.glasstoys entry:focus, .glasstoys spinbutton:focus { border-color: @gt_accent; box-shadow: 0 0 0 3px alpha(@gt_accent, 0.25); }
.glasstoys entry image { color: @gt_dim; }
.glasstoys entry selection, .glasstoys textview text selection, .glasstoys label selection { background-color: alpha(@gt_accent, 0.45); color: @gt_fg; }
.glasstoys entry.search { border-radius: 12px; padding: 7px 12px; }
.glasstoys entry.hero-search { font-size: 22px; background-color: transparent; border: none; box-shadow: none; padding: 4px 2px; }
.glasstoys spinbutton { padding: 0 0 0 8px; }
.glasstoys spinbutton entry { background: transparent; border: none; box-shadow: none; padding: 0; min-width: 40px; }
.glasstoys spinbutton button { background-color: transparent; border: none; box-shadow: none; border-radius: 8px; padding: 2px 8px; }
.glasstoys spinbutton button:hover { background-color: @gt_hover; }
.glasstoys textview, .glasstoys textview text { background-color: transparent; color: @gt_fg; }
.glasstoys .editor { background-color: @gt_input; border-radius: 12px; border: 1px solid @gt_card_border; padding: 4px; }
.glasstoys combobox button, .glasstoys button.combo { padding: 4px 10px; }
.glasstoys combobox arrow, .glasstoys combobox button image { color: @gt_dim; }

.glasstoys switch { background-color: @gt_off; background-image: none; border: none; border-radius: 999px;
    min-width: 46px; min-height: 26px; box-shadow: inset 0 1px 2px alpha(black, 0.25); transition: background-color 200ms ease; }
.glasstoys switch:checked { background-color: @gt_success; }
.glasstoys switch.accent:checked { background-color: @gt_accent; }
.glasstoys switch slider { background-color: white; background-image: none; border: none; border-radius: 999px;
    min-width: 22px; min-height: 22px; margin: 2px; box-shadow: 0 2px 5px alpha(black, 0.3), 0 0 0 0.5px alpha(black, 0.06); }
.glasstoys switch image { color: transparent; }

.glasstoys scale trough { background-color: @gt_off; background-image: none; border: none; border-radius: 999px; min-height: 5px; min-width: 5px; }
.glasstoys scale highlight { background-color: @gt_accent; background-image: none; border: none; border-radius: 999px; }
.glasstoys scale slider { background-color: white; background-image: none; border: none; border-radius: 999px;
    min-width: 20px; min-height: 20px; margin: -8px; box-shadow: 0 1px 5px alpha(black, 0.35); }
.glasstoys scale value { color: @gt_dim; font-size: 11px; }
.glasstoys scale marks mark indicator { color: @gt_faint; }
.glasstoys checkbutton check, .glasstoys radiobutton radio { background-image: none; background-color: @gt_input;
    border: 1px solid @gt_btn_border; color: white; min-width: 16px; min-height: 16px; }
.glasstoys checkbutton check:checked, .glasstoys radiobutton radio:checked { background-color: @gt_accent; border-color: @gt_accent; }
.glasstoys checkbutton label, .glasstoys radiobutton label { color: @gt_fg; }
.glasstoys progressbar trough { background-color: @gt_off; border: none; border-radius: 99px; min-height: 6px; }
.glasstoys progressbar progress { background-image: linear-gradient(to right, @gt_accent_hi, @gt_accent); border: none; border-radius: 99px; min-height: 6px; }
.glasstoys spinner { color: @gt_accent; }

/* ── lists ────────────────────────────────────────────────── */
.glasstoys list, .glasstoys list row, .glasstoys viewport, .glasstoys scrolledwindow, .glasstoys stack,
.glasstoys treeview, .glasstoys iconview, .glasstoys flowbox, .glasstoys flowboxchild { background-color: transparent; background-image: none; }
.glasstoys row.nav { border-radius: 10px; padding: 6px 8px; margin: 1px 10px; transition: background-color 140ms ease; }
.glasstoys row.nav:hover { background-color: @gt_hover; }
.glasstoys row.nav:selected { background-color: @gt_sel; }
.glasstoys row.nav:selected label { color: @gt_fg; font-weight: 700; }
.glasstoys row.result { border-radius: 12px; padding: 7px 10px; margin: 1px 8px; transition: background-color 120ms ease; }
.glasstoys row.result:hover { background-color: @gt_hover; }
.glasstoys row.result:selected { background-color: @gt_sel; box-shadow: inset 0 1px @gt_sheen; }
.glasstoys row.result:selected label { color: @gt_fg; }
.glasstoys row.plain { padding: 0; }
.glasstoys row.plain:hover, .glasstoys row.plain:selected { background-color: transparent; }
.glasstoys row.item { border-radius: 10px; padding: 4px 8px; margin: 0 6px; }
.glasstoys row.item:hover { background-color: @gt_hover; }
.glasstoys row.item:selected { background-color: @gt_sel; }
.glasstoys treeview.view { color: @gt_fg; background-color: transparent; }
.glasstoys treeview.view:selected { background-color: @gt_sel; color: @gt_fg; }
.glasstoys treeview.view header button { background-color: transparent; border: none; box-shadow: none; padding: 4px 8px; border-radius: 0; }
.glasstoys treeview.view header button label { color: @gt_dim; font-weight: 700; font-size: 11px; }
.glasstoys scrollbar { background-color: transparent; border: none; }
.glasstoys scrollbar slider { background-color: alpha(@gt_fg, 0.28); border: none; border-radius: 999px; min-width: 6px; min-height: 6px; }
.glasstoys scrollbar slider:hover { background-color: alpha(@gt_fg, 0.45); }
.glasstoys scrolledwindow undershoot, .glasstoys scrolledwindow overshoot { background: none; }

/* ── small parts ──────────────────────────────────────────── */
.glasstoys .kbd { background-color: @gt_btn; border: 1px solid @gt_btn_border; border-bottom-width: 2px;
    border-radius: 6px; padding: 0 6px; font-size: 11px; font-weight: 600; color: @gt_dim; min-height: 18px; }
.glasstoys .badge { background-color: alpha(@gt_accent, 0.22); color: @gt_accent; border-radius: 999px; padding: 1px 8px; font-size: 10.5px; font-weight: 700; }
.glasstoys .badge.green { background-color: alpha(@gt_success, 0.2); color: @gt_success; }
.glasstoys .badge.orange { background-color: alpha(@gt_warning, 0.2); color: @gt_warning; }
.glasstoys .badge.red { background-color: alpha(@gt_danger, 0.2); color: @gt_danger; }
.glasstoys .badge.grey { background-color: @gt_hover; color: @gt_dim; }
.glasstoys .status-dot { min-width: 7px; min-height: 7px; border-radius: 99px; background-color: @gt_success; }
.glasstoys .status-dot.off { background-color: @gt_off; }
.glasstoys .warning-box { background-color: alpha(@gt_warning, 0.12); border: 1px solid alpha(@gt_warning, 0.3); border-radius: 12px; padding: 10px 12px; }
.glasstoys .info-box { background-color: alpha(@gt_accent, 0.10); border: 1px solid alpha(@gt_accent, 0.25); border-radius: 12px; padding: 10px 12px; }
.glasstoys button.emoji-btn { font-size: 17px; padding: 2px 4px; min-height: 26px; }
.glasstoys button.emoji-btn label { font-size: 17px; }
.glasstoys .recording { color: @gt_accent; font-weight: 700; }

/* popovers, menus and tooltips are separate windows: give them solid glass-like fills */
popover, popover.background { background-color: @gt_menu; border: 1px solid @gt_card_border; border-radius: 14px; box-shadow: 0 10px 30px alpha(black, 0.35); }
popover label { color: @gt_fg; }
popover modelbutton { border-radius: 8px; padding: 6px 10px; }
popover modelbutton:hover { background-color: @gt_hover; }
menu, .menu, .context-menu { background-color: @gt_menu; border-radius: 10px; padding: 4px; border: 1px solid @gt_card_border; }
menu menuitem { border-radius: 7px; padding: 6px 12px; color: @gt_fg; }
menu menuitem:hover { background-color: @gt_accent; color: white; }
menu menuitem:hover label { color: white; }
tooltip, tooltip.background { background-color: alpha(@gt_menu, 0.97); border-radius: 9px; border: 1px solid @gt_card_border; }
tooltip label { color: @gt_fg; padding: 2px 4px; }
"""

THEME = None


def init_theme(config):
    global THEME
    THEME = Theme(config)
    THEME.install()
    return THEME


# ───────────────────────────────────────────────────────────── drawing ──


def rounded_rect(cr, x, y, w, h, r):
    """Rounded rectangle with Apple-style continuous ("squircle") corners."""
    r = max(0.0, min(r, w / 2, h / 2))
    if r <= 0:
        cr.rectangle(x, y, w, h)
        return
    k = 0.552 * 1.18     # stretch the bezier handles a little for a smoother curvature ramp
    e = min(r * 1.18, w / 2, h / 2)
    cr.new_sub_path()
    cr.move_to(x + e, y)
    cr.line_to(x + w - e, y)
    cr.curve_to(x + w - e + r * k, y, x + w, y + e - r * k, x + w, y + e)
    cr.line_to(x + w, y + h - e)
    cr.curve_to(x + w, y + h - e + r * k, x + w - e + r * k, y + h, x + w - e, y + h)
    cr.line_to(x + e, y + h)
    cr.curve_to(x + e - r * k, y + h, x, y + h - e + r * k, x, y + h - e)
    cr.line_to(x, y + e)
    cr.curve_to(x, y + e - r * k, x + e - r * k, y, x + e, y)
    cr.close_path()


def paint_shadow(cr, x, y, w, h, r, spread=24, alpha=0.38, dy=10):
    """Soft drop shadow made of stacked translucent rounded rects."""
    steps = max(6, spread // 2)
    for i in range(steps):
        t = i / steps
        grow = spread * (1 - t)
        a = alpha * (t ** 2.2) / steps * 3.2
        rounded_rect(cr, x - grow, y - grow + dy * (1 - t * 0.6), w + 2 * grow, h + 2 * grow, r + grow)
        cr.set_source_rgba(0, 0, 0, a)
        cr.fill()


def paint_glass(cr, x, y, w, h, r, backdrop=None, screen_origin=(0, 0), kind="app", tint=None,
                emphasis=1.0, shadow=True):
    """Paint a glass panel. `screen_origin` is where the context's (0, 0) is on screen."""
    theme = THEME
    dark = theme.dark if theme else True
    if shadow:
        paint_shadow(cr, x, y, w, h, r, spread=22, alpha=0.42 if dark else 0.22)
    cr.save()
    rounded_rect(cr, x, y, w, h, r)
    cr.clip()
    if backdrop is not None:
        backdrop.paint(cr, *screen_origin)
    tr, tg, tb, ta = tint or (theme.tint(kind) if theme else (0.1, 0.1, 0.12, 0.6))
    if backdrop is None:
        ta = min(1.0, ta + 0.25)
    cr.set_source_rgba(tr, tg, tb, ta)
    cr.paint()
    # top sheen: light pooling along the upper edge
    g = cairo.LinearGradient(0, y, 0, y + min(h, 220))
    g.add_color_stop_rgba(0, 1, 1, 1, (0.10 if dark else 0.38) * emphasis)
    g.add_color_stop_rgba(0.35, 1, 1, 1, (0.03 if dark else 0.12) * emphasis)
    g.add_color_stop_rgba(1, 1, 1, 1, 0)
    cr.set_source(g)
    cr.paint()
    # inner glow toward the bottom edge (light refracted through the slab)
    g = cairo.LinearGradient(0, y + h - 60, 0, y + h)
    g.add_color_stop_rgba(0, 1, 1, 1, 0)
    g.add_color_stop_rgba(1, 1, 1, 1, (0.045 if dark else 0.10) * emphasis)
    cr.set_source(g)
    cr.paint()
    cr.restore()
    # rim light: bright on the top-left, fading, picking up again bottom-right
    cr.save()
    rounded_rect(cr, x + 0.75, y + 0.75, w - 1.5, h - 1.5, r - 0.75)
    g = cairo.LinearGradient(x, y, x + w * 0.35, y + h)
    g.add_color_stop_rgba(0, 1, 1, 1, (0.42 if dark else 0.9) * emphasis)
    g.add_color_stop_rgba(0.4, 1, 1, 1, (0.08 if dark else 0.35) * emphasis)
    g.add_color_stop_rgba(0.75, 1, 1, 1, (0.05 if dark else 0.3) * emphasis)
    g.add_color_stop_rgba(1, 1, 1, 1, (0.18 if dark else 0.6) * emphasis)
    cr.set_source(g)
    cr.set_line_width(1.5)
    cr.stroke()
    # hairline outline to separate from busy backgrounds
    rounded_rect(cr, x, y, w, h, r)
    cr.set_source_rgba(0, 0, 0, 0.45 if dark else 0.10)
    cr.set_line_width(0.75)
    cr.stroke()
    cr.restore()


# ───────────────────────────────────────────────────────────── motion ──


def ease_out_cubic(t):
    return 1 - (1 - t) ** 3


def ease_in_out(t):
    return 3 * t * t - 2 * t * t * t


def ease_out_back(t, s=1.4):
    t -= 1
    return t * t * ((s + 1) * t + s) + 1


def spring(t, damping=7.0, freq=2.2):
    """Critically-ish damped spring from 0 to 1, slight overshoot: Liquid Glass's fluid motion."""
    return 1 - math.exp(-damping * t) * math.cos(freq * math.pi * t)


class Animation:
    def __init__(self, duration_ms, step, done=None, ease=ease_out_cubic):
        self.duration = max(1, duration_ms) / 1000
        self.step, self.done, self.ease = step, done, ease
        self.start = time.monotonic()
        self.source = 0
        if THEME is not None and not THEME.animations:
            self.finish()
            return
        self.step(self.ease(0.0))
        self.source = GLib.timeout_add(8, self._tick, priority=GLib.PRIORITY_HIGH_IDLE)

    def _tick(self):
        t = min(1.0, (time.monotonic() - self.start) / self.duration)
        try:
            self.step(self.ease(t))
        except Exception as e:
            print("animation error:", e, flush=True)
            t = 1.0
        if t >= 1.0:
            self.source = 0
            if self.done:
                self.done()
            return False
        return True

    def finish(self):
        if self.source:
            GLib.source_remove(self.source)
            self.source = 0
        self.step(1.0)
        if self.done:
            self.done()

    def cancel(self):
        if self.source:
            GLib.source_remove(self.source)
            self.source = 0


def animate(duration_ms, step, done=None, ease=ease_out_cubic):
    return Animation(duration_ms, step, done, ease)


# ───────────────────────────────────────────────────────────── icons ──

_icon_cache = {}


def symbolic_pixbuf(name, size, color=(1, 1, 1, 1)):
    key = (name, size, color)
    if key in _icon_cache:
        return _icon_cache[key]
    theme = Gtk.IconTheme.get_default()
    pb = None
    for n in (name if isinstance(name, (list, tuple)) else [name]):
        info = theme.lookup_icon(n, size, Gtk.IconLookupFlags.FORCE_SYMBOLIC | Gtk.IconLookupFlags.FORCE_SIZE)
        if info is not None:
            try:
                rgba = Gdk.RGBA(*color)
                pb, _ = info.load_symbolic(rgba, None, None, None)
                break
            except GLib.Error:
                continue
    _icon_cache[key] = pb
    return pb


def paint_app_icon(cr, x, y, size, icon, gradient="blue", glyph_scale=0.56):
    """iOS-style app icon: gradient squircle, glossy sheen, white glyph."""
    top, bottom = GRADIENTS.get(gradient, GRADIENTS["blue"])
    r = size * 0.235
    cr.save()
    rounded_rect(cr, x, y + size * 0.04, size, size, r)
    cr.set_source_rgba(0, 0, 0, 0.22)
    cr.fill()
    rounded_rect(cr, x, y, size, size, r)
    cr.clip()
    g = cairo.LinearGradient(0, y, 0, y + size)
    g.add_color_stop_rgb(0, *hex_rgb(top))
    g.add_color_stop_rgb(1, *hex_rgb(bottom))
    cr.set_source(g)
    cr.paint()
    g = cairo.RadialGradient(x + size * 0.3, y - size * 0.1, 0, x + size * 0.3, y - size * 0.1, size * 0.95)
    g.add_color_stop_rgba(0, 1, 1, 1, 0.35)
    g.add_color_stop_rgba(1, 1, 1, 1, 0)
    cr.set_source(g)
    cr.paint()
    gs = int(size * glyph_scale)
    pb = symbolic_pixbuf(icon, gs)
    if pb is not None:
        Gdk.cairo_set_source_pixbuf(cr, pb, x + (size - pb.get_width()) / 2, y + (size - pb.get_height()) / 2)
        cr.paint()
    cr.restore()
    cr.save()
    rounded_rect(cr, x + 0.5, y + 0.5, size - 1, size - 1, r)
    g = cairo.LinearGradient(0, y, 0, y + size)
    g.add_color_stop_rgba(0, 1, 1, 1, 0.45)
    g.add_color_stop_rgba(0.5, 1, 1, 1, 0.05)
    g.add_color_stop_rgba(1, 1, 1, 1, 0.12)
    cr.set_source(g)
    cr.set_line_width(1)
    cr.stroke()
    cr.restore()


class AppIcon(Gtk.DrawingArea):
    def __init__(self, icon, gradient="blue", size=32):
        super().__init__()
        self.icon, self.gradient, self.size = icon, gradient, size
        self.set_size_request(size, int(size * 1.06))
        self.set_valign(Gtk.Align.CENTER)
        self.connect("draw", lambda _w, cr: paint_app_icon(cr, 0, 0, self.size, self.icon, self.gradient))


def icon_image(name, size=16, css=None):
    img = Gtk.Image.new_from_icon_name(name, Gtk.IconSize.BUTTON)
    img.set_pixel_size(size)
    if css:
        img.get_style_context().add_class(css)
    return img


# ──────────────────────────────────────────────────────── glass windows ──


def rgba_visual(win):
    visual = win.get_screen().get_rgba_visual()
    if visual is not None:
        win.set_visual(visual)


class GlassWindow(Gtk.Window):
    """An undecorated translucent window that paints a Liquid Glass panel.

    kind="app": long-lived window with wallpaper glass, traffic-light header, drag and resize.
    kind="popup": transient popup; call `capture_backdrop()` before showing it.
    """

    def __init__(self, kind="app", radius=22, shadow=30, title="", resizable=True, header=True,
                 popup_type=False):
        super().__init__(type=Gtk.WindowType.POPUP if popup_type else Gtk.WindowType.TOPLEVEL)
        self.kind, self.radius, self.margin = kind, radius, shadow
        self.backdrop = None
        self.resizable_glass = resizable and kind == "app"
        self.set_title(title)
        self.set_decorated(False)
        self.set_app_paintable(True)
        rgba_visual(self)
        self.get_style_context().add_class("glasstoys")
        self.get_style_context().add_class(f"glass-{kind}")
        self.outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.outer.set_margin_start(shadow)
        self.outer.set_margin_end(shadow)
        self.outer.set_margin_top(shadow)
        self.outer.set_margin_bottom(shadow)
        super().add(self.outer)
        self.header = None
        if kind == "app" and header:
            self.header = GlassHeader(self, title)
            self.outer.pack_start(self.header, False, False, 0)
        self.body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.outer.pack_start(self.body, True, True, 0)
        self.connect("draw", self._on_draw)
        self.connect("size-allocate", self._update_input_shape)
        self.connect("configure-event", lambda *_: self.queue_draw() or False)
        if THEME is not None:
            self._theme_cb = self.queue_draw
            THEME.on_change.append(self._theme_cb)
            self.connect("destroy", lambda *_: self._theme_cb in THEME.on_change and THEME.on_change.remove(self._theme_cb))
        if self.resizable_glass:
            self.add_events(Gdk.EventMask.POINTER_MOTION_MASK | Gdk.EventMask.BUTTON_PRESS_MASK)
            self.connect("motion-notify-event", self._edge_motion)
            self.connect("button-press-event", self._edge_press)
        self._maximized = False
        self.connect("window-state-event", self._on_state)

    def add(self, child):
        self.body.pack_start(child, True, True, 0)

    # geometry helpers: callers think in terms of the visible glass rect
    def set_glass_size(self, w, h):
        self.set_default_size(w + 2 * self.margin, h + 2 * self.margin)

    def move_glass(self, x, y):
        self._target_pos = (int(x - self.margin), int(y - self.margin))
        self.move(*self._target_pos)

    def glass_rect(self):
        a = self.get_allocation()
        m = 0 if self._maximized else self.margin
        return m, m, a.width - 2 * m, a.height - 2 * m

    def capture_backdrop(self, rect=None):
        self.backdrop = capture.screen_backdrop(rect)

    def capture_backdrop_around(self, x, y, w, h):
        """Capture just what is behind a glass rect at (x, y, w, h) instead of the whole screen:
        far cheaper on Wayland, where the shell renders and PNG-encodes every captured pixel."""
        dw, dh = self.get_default_size()            # the window is never smaller than this
        w, h = max(w, dw - 2 * self.margin), max(h, dh - 2 * self.margin)
        self.capture_backdrop(capture.backdrop_rect(x, y, w, h))

    def _on_state(self, _w, ev):
        maxed = bool(ev.new_window_state & (Gdk.WindowState.MAXIMIZED | Gdk.WindowState.FULLSCREEN))
        if maxed != self._maximized:
            self._maximized = maxed
            m = 0 if maxed else self.margin
            for side in ("start", "end", "top", "bottom"):
                getattr(self.outer, f"set_margin_{side}")(m)
            self.queue_draw()
        return False

    def _on_draw(self, _w, cr):
        cr.save()
        cr.set_operator(cairo.OPERATOR_SOURCE)
        cr.set_source_rgba(0, 0, 0, 0)
        cr.paint()
        cr.restore()
        x, y, w, h = self.glass_rect()
        backdrop = self.backdrop
        if backdrop is None and self.kind == "app" and THEME is not None:
            backdrop = capture.wallpaper_backdrop(THEME.dark)
        gw = self.get_window()
        ox, oy = gw.get_origin()[1:] if gw is not None else (0, 0)
        paint_glass(cr, x, y, w, h, 0 if self._maximized else self.radius, backdrop, (ox, oy), self.kind,
                    shadow=not self._maximized)
        return False

    def _update_input_shape(self, *_):
        gw = self.get_window()
        if gw is None:
            return
        x, y, w, h = self.glass_rect()
        import cairo as _c
        region = _c.Region(_c.RectangleInt(int(x), int(y), int(w), int(h)))
        self.input_shape_combine_region(region)

    # resize from the glass edges
    EDGE = 7

    def _edge_at(self, ex, ey):
        if self._maximized:
            return None
        x, y, w, h = self.glass_rect()
        e = self.EDGE
        left, right = ex < x + e, ex > x + w - e
        top, bottom = ey < y + e, ey > y + h - e
        E = Gdk.WindowEdge
        if top and left:
            return E.NORTH_WEST
        if top and right:
            return E.NORTH_EAST
        if bottom and left:
            return E.SOUTH_WEST
        if bottom and right:
            return E.SOUTH_EAST
        if left:
            return E.WEST
        if right:
            return E.EAST
        if top:
            return E.NORTH
        if bottom:
            return E.SOUTH
        return None

    _CURSORS = {"NORTH_WEST": "nw-resize", "NORTH_EAST": "ne-resize", "SOUTH_WEST": "sw-resize",
                "SOUTH_EAST": "se-resize", "WEST": "w-resize", "EAST": "e-resize", "NORTH": "n-resize",
                "SOUTH": "s-resize"}

    def _edge_motion(self, _w, ev):
        edge = self._edge_at(ev.x, ev.y)
        gw = self.get_window()
        if gw is not None:
            name = self._CURSORS.get(edge.value_nick.upper().replace("-", "_")) if edge is not None else None
            gw.set_cursor(Gdk.Cursor.new_from_name(gw.get_display(), name) if name else None)
        return False

    def _edge_press(self, _w, ev):
        if ev.button != 1:
            return False
        edge = self._edge_at(ev.x, ev.y)
        if edge is None:
            return False
        self.begin_resize_drag(edge, ev.button, int(ev.x_root), int(ev.y_root), ev.time)
        return True

    def fade_in(self, dy=10, duration=220):
        if THEME is not None and not THEME.animations:
            self.show_all()
            if getattr(self, "_target_pos", None):
                self.move(*self._target_pos)
            return
        self.set_opacity(0)
        self.show_all()
        # the window manager may not have applied our move yet: animate from where we asked to be
        x, y = getattr(self, "_target_pos", None) or self.get_position()
        self._target_pos = None

        def step(t):
            self.set_opacity(min(1.0, t * 1.4))
            if dy:
                self.move(x, int(y + dy * (1 - t)))
        animate(duration, step, ease=ease_out_cubic)

    def fade_out(self, done=None, duration=140):
        def finish():
            self.hide()
            self.set_opacity(1)
            if done:
                done()
        if THEME is not None and not THEME.animations:
            finish()
            return
        animate(duration, lambda t: self.set_opacity(1 - t), finish)


def present_focused(win, startup_id=None):
    """Raise a window and give it keyboard focus, even when the daemon was in the background."""
    gi.require_version("GdkX11", "3.0")
    from gi.repository import GdkX11
    if startup_id:
        win.set_startup_id(startup_id)
    win.realize()
    gw = win.get_window()
    ts = GdkX11.x11_get_server_time(gw) if isinstance(gw, GdkX11.X11Window) else Gtk.get_current_event_time()
    win.present_with_time(ts)
    gw.focus(ts)
    from . import gshell
    if gshell.active():             # Wayland: ask GNOME Shell, our own activation is ignored
        gshell.Bridge.get().call_async("FocusX11", "(u)", (gw.get_xid(),))


class GlassHeader(Gtk.EventBox):
    """Title bar with macOS-style traffic lights; drag to move, double-click to maximize."""

    def __init__(self, window, title="", subtitle=None):
        super().__init__()
        self.window = window
        self.set_visible_window(False)
        box = Gtk.Box(spacing=8)
        box.set_margin_start(16)
        box.set_margin_end(12)
        box.set_margin_top(12)
        box.set_margin_bottom(6)
        tl = Gtk.Box(spacing=8)
        tl.get_style_context().add_class("tl-box")
        for cls, icon, cb in (("close", "window-close-symbolic", lambda *_: window.close()),
                              ("min", "window-minimize-symbolic", lambda *_: window.iconify()),
                              ("max", "window-maximize-symbolic", lambda *_: self.toggle_max())):
            b = Gtk.Button()
            b.set_image(icon_image(icon, 9))
            b.set_relief(Gtk.ReliefStyle.NONE)
            b.set_can_focus(False)
            b.get_style_context().add_class("tl")
            b.get_style_context().add_class(cls)
            b.set_valign(Gtk.Align.CENTER)
            b.connect("clicked", cb)
            tl.pack_start(b, False, False, 0)
        box.pack_start(tl, False, False, 0)
        self.title = Gtk.Label(label=title)
        self.title.get_style_context().add_class("heading")
        self.title.get_style_context().add_class("dim")
        self.center = Gtk.Box()
        self.center.set_center_widget(self.title)
        box.pack_start(self.center, True, True, 0)
        self.end = Gtk.Box(spacing=6)
        box.pack_end(self.end, False, False, 0)
        self.add(box)
        self.connect("button-press-event", self._press)

    def toggle_max(self):
        if self.window.is_maximized():
            self.window.unmaximize()
        else:
            self.window.maximize()

    def _press(self, _w, ev):
        if ev.type == Gdk.EventType._2BUTTON_PRESS and ev.button == 1:
            self.toggle_max()
            return True
        if ev.button == 1:
            self.window.begin_move_drag(ev.button, int(ev.x_root), int(ev.y_root), ev.time)
            return True
        if ev.button == 3:
            self.window.get_window().show_window_menu(ev)
            return True
        return False


# ──────────────────────────────────────────────────────────── overlays ──


class Overlay(Gtk.Window):
    """Borderless, transparent, always-on-top window. Optionally click-through."""

    def __init__(self, click_through=True, override=True, focus=False):
        super().__init__(type=Gtk.WindowType.POPUP if override else Gtk.WindowType.TOPLEVEL)
        self.click_through = click_through
        self.set_decorated(False)
        self.set_app_paintable(True)
        self.set_skip_taskbar_hint(True)
        self.set_skip_pager_hint(True)
        self.set_keep_above(True)
        self.set_accept_focus(focus)
        self.set_focus_on_map(focus)
        rgba_visual(self)
        self.get_style_context().add_class("glasstoys")
        self.connect("realize", self._on_realize)
        self.connect("size-allocate", lambda *_: self._apply_click_through())

    def _on_realize(self, *_):
        self._apply_click_through()

    def _apply_click_through(self):
        if self.click_through and self.get_window() is not None:
            self.input_shape_combine_region(cairo.Region())

    @staticmethod
    def clear(cr):
        cr.save()
        cr.set_operator(cairo.OPERATOR_SOURCE)
        cr.set_source_rgba(0, 0, 0, 0)
        cr.paint()
        cr.restore()


class Osd:
    """Floating glass toast near the bottom of the screen ("Copied #0A84FF")."""

    def __init__(self, config):
        self.config = config
        self.win = None
        self.hide_source = 0
        self.anim = None

    def show(self, title, subtitle=None, icon="emblem-ok-symbolic", gradient="blue", swatch=None, timeout=1600):
        if not self.config.get("general", "osd"):
            return
        if self.win is not None:
            self.win.destroy()
        if self.hide_source:
            GLib.source_remove(self.hide_source)
        win = GlassWindow(kind="popup", radius=22, shadow=26, header=False, popup_type=True)
        win.set_type_hint(Gdk.WindowTypeHint.NOTIFICATION)
        win.set_accept_focus(False)
        win.set_keep_above(True)
        box = Gtk.Box(spacing=12)
        box.set_margin_start(14)
        box.set_margin_end(20)
        box.set_margin_top(12)
        box.set_margin_bottom(12)
        if swatch is not None:
            sw = Gtk.DrawingArea()
            sw.set_size_request(34, 34)

            def draw_sw(_w, cr, c=swatch):
                rounded_rect(cr, 1, 1, 32, 32, 9)
                cr.set_source_rgb(*c)
                cr.fill_preserve()
                cr.set_source_rgba(1, 1, 1, 0.35)
                cr.set_line_width(1)
                cr.stroke()
            sw.connect("draw", draw_sw)
            box.pack_start(sw, False, False, 0)
        else:
            box.pack_start(AppIcon(icon, gradient, 34), False, False, 0)
        texts = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=1)
        texts.set_valign(Gtk.Align.CENTER)
        t = Gtk.Label(label=title, xalign=0)
        t.get_style_context().add_class("heading")
        t.set_ellipsize(Pango.EllipsizeMode.END)
        t.set_max_width_chars(48)
        texts.pack_start(t, False, False, 0)
        if subtitle:
            s = Gtk.Label(label=subtitle, xalign=0)
            s.get_style_context().add_class("dim")
            s.get_style_context().add_class("caption")
            s.set_ellipsize(Pango.EllipsizeMode.END)
            s.set_max_width_chars(56)
            texts.pack_start(s, False, False, 0)
        box.pack_start(texts, False, False, 0)
        win.add(box)
        win.outer.show_all()
        _min, nat = win.get_preferred_size()
        mon = capture.monitor_at_pointer()
        wa = mon["workarea"]
        gx = wa.x + (wa.width - (nat.width - 2 * win.margin)) // 2
        gy = wa.y + wa.height - (nat.height - 2 * win.margin) - 70
        win.capture_backdrop((gx, gy, nat.width - 2 * win.margin, nat.height - 2 * win.margin))
        win.move_glass(gx, gy)
        win.connect("realize", lambda w: w.input_shape_combine_region(cairo.Region()))
        self.win = win
        win.fade_in(dy=14, duration=260)
        self.hide_source = GLib.timeout_add(timeout, self._hide, win)

    def _hide(self, win):
        self.hide_source = 0
        win.fade_out(lambda: (win.destroy(), setattr(self, "win", None) if self.win is win else None), 220)
        return False


# ──────────────────────────────────────────────────────── small widgets ──


def label(text, *classes, xalign=0.0, wrap=False, ellipsize=False, selectable=False, markup=False):
    lb = Gtk.Label(xalign=xalign)
    if markup:
        lb.set_markup(text)
    else:
        lb.set_text(text)
    for c in classes:
        lb.get_style_context().add_class(c)
    if wrap:
        lb.set_line_wrap(True)
        lb.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)
    if ellipsize:
        lb.set_ellipsize(Pango.EllipsizeMode.END)
    if selectable:
        lb.set_selectable(True)
    return lb


def button(text=None, icon=None, *classes, tooltip=None, cb=None):
    b = Gtk.Button()
    if text and icon:
        box = Gtk.Box(spacing=6)
        box.pack_start(icon_image(icon, 16), False, False, 0)
        box.pack_start(Gtk.Label(label=text), False, False, 0)
        box.set_halign(Gtk.Align.CENTER)
        b.add(box)
    elif icon:
        b.add(icon_image(icon, 16))
        b.get_style_context().add_class("icon")
    else:
        b.set_label(text or "")
    for c in classes:
        b.get_style_context().add_class(c)
    if tooltip:
        b.set_tooltip_text(tooltip)
    if cb:
        b.connect("clicked", lambda *_: cb())
    return b


def kbd(text):
    lb = Gtk.Label(label=text)
    lb.get_style_context().add_class("kbd")
    lb.set_valign(Gtk.Align.CENTER)
    return lb


def accel_chips(accel):
    """Render an accelerator ("<Super><Shift>c") as keycaps."""
    box = Gtk.Box(spacing=3)
    for part in accel_parts(accel):
        box.pack_start(kbd(part), False, False, 0)
    return box


def accel_parts(accel):
    if not accel:
        return []
    key, mods = Gtk.accelerator_parse(accel)
    names = []
    if mods & Gdk.ModifierType.SUPER_MASK or "<Super>" in accel:
        names.append("Super")
    if mods & Gdk.ModifierType.CONTROL_MASK:
        names.append("Ctrl")
    if mods & Gdk.ModifierType.MOD1_MASK:
        names.append("Alt")
    if mods & Gdk.ModifierType.SHIFT_MASK:
        names.append("Shift")
    if key:
        kn = Gdk.keyval_name(key) or ""
        pretty = {"space": "Space", "Return": "Enter", "grave": "`", "Escape": "Esc", "period": ".",
                  "comma": ",", "minus": "−", "equal": "=", "plus": "+", "Print": "PrtSc", "Tab": "Tab",
                  "BackSpace": "⌫", "Up": "↑", "Down": "↓", "Left": "←", "Right": "→"}.get(kn)
        names.append(pretty or (kn.upper() if len(kn) == 1 else kn))
    return names


def accel_label(accel):
    return " + ".join(accel_parts(accel)) if accel else "Not set"


def card(*children, spacing=0, flat=False):
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=spacing)
    box.get_style_context().add_class("card")
    if flat:
        box.get_style_context().add_class("flat")
    for i, ch in enumerate(children):
        if i:
            box.pack_start(separator(), False, False, 0)
        box.pack_start(ch, False, False, 0)
    return box


def separator():
    s = Gtk.Box()
    s.get_style_context().add_class("separator-line")
    s.set_margin_start(16)
    s.set_margin_end(16)
    return s


class Segmented(Gtk.Box):
    """macOS-style segmented control. options: [(value, label)]."""

    def __init__(self, options, value, on_change):
        super().__init__(spacing=2)
        self.get_style_context().add_class("segmented")
        self.set_valign(Gtk.Align.CENTER)
        self.buttons = {}
        self._lock = False
        for val, text in options:
            b = Gtk.ToggleButton(label=text)
            b.set_can_focus(False)
            b.connect("toggled", self._toggled, val, on_change)
            self.buttons[val] = b
            self.pack_start(b, False, False, 0)
        self.set_value(value)

    def set_value(self, value):
        self._lock = True
        for v, b in self.buttons.items():
            b.set_active(v == value)
        self._lock = False

    def _toggled(self, b, val, on_change):
        if self._lock:
            return
        if not b.get_active():
            self._lock = True
            b.set_active(True)
            self._lock = False
            return
        self.set_value(val)
        on_change(val)


def scrolled(child, hpolicy=Gtk.PolicyType.NEVER, vpolicy=Gtk.PolicyType.AUTOMATIC):
    sw = Gtk.ScrolledWindow()
    sw.set_policy(hpolicy, vpolicy)
    sw.set_overlay_scrolling(True)
    sw.add(child)
    return sw


def human_size(n):
    n = float(n)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if abs(n) < 1000 or unit == "TB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1000
    return f"{n:.1f} PB"


def pixbuf_from_surface(surface):
    return Gdk.pixbuf_get_from_surface(surface, 0, 0, surface.get_width(), surface.get_height())
