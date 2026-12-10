"""Global shortcuts through GNOME's custom keybindings (gsettings), plus conflict detection.

Every GlassToys binding lives at a path starting with `glasstoys-`, so syncing and
uninstalling never touch anyone else's bindings (flameshot, clipshelf, ...).
"""

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, Gio, Gtk

MK = "org.gnome.settings-daemon.plugins.media-keys"
BASE = "/org/gnome/settings-daemon/plugins/media-keys/custom-keybindings/"
PREFIX = BASE + "glasstoys-"

SYSTEM_SCHEMAS = ("org.gnome.desktop.wm.keybindings", "org.gnome.shell.keybindings",
                  "org.gnome.mutter.keybindings", "org.gnome.mutter.wayland.keybindings", MK)

# IBus grabs these itself (stock: emoji <Super>period / <Super>semicolon, Unicode <Control><Shift>u),
# so a GNOME shortcut on the same keys fires both.
IBUS_EMOJI = "org.freedesktop.ibus.panel.emoji"
IBUS_KEYS = (("hotkey", "IBus: emoji input"), ("unicode-hotkey", "IBus: Unicode input"))

MOD_ORDER = ((Gdk.ModifierType.SHIFT_MASK, "<Shift>"), (Gdk.ModifierType.CONTROL_MASK, "<Control>"),
             (Gdk.ModifierType.MOD1_MASK, "<Alt>"), (Gdk.ModifierType.SUPER_MASK, "<Super>"))


def _schema_source():
    return Gio.SettingsSchemaSource.get_default()


def have_schema(name):
    src = _schema_source()
    return bool(src and src.lookup(name, True))


def normalize(accel):
    """Canonical form used for storage and comparisons, e.g. '<Shift><Super>c'."""
    if not accel:
        return ""
    key, mods = Gtk.accelerator_parse(accel)
    if "<Super>" in accel or "<Mod4>" in accel:
        mods |= Gdk.ModifierType.SUPER_MASK
    if not key:
        return ""
    key = Gdk.keyval_to_lower(key)
    prefix = "".join(tag for mask, tag in MOD_ORDER if mods & mask)
    return prefix + (Gdk.keyval_name(key) or "")


def from_event(ev):
    """Accelerator from a key-press event, or None if only modifiers are held."""
    keyval = Gdk.keyval_to_lower(ev.keyval)
    name = Gdk.keyval_name(keyval) or ""
    if name.startswith(("Shift", "Control", "Alt", "Super", "Meta", "ISO_Level", "Hyper")):
        return None
    mods = ev.state & Gtk.accelerator_get_default_mod_mask()
    prefix = "".join(tag for mask, tag in MOD_ORDER if mods & mask)
    if ev.state & Gdk.ModifierType.MOD4_MASK and "<Super>" not in prefix:
        prefix += "<Super>"
    return prefix + name


def accels(value):
    """Normalized accelerators from a gsettings value ('as' list, 's' string or None)."""
    if isinstance(value, str):
        value = [value]
    out = []
    for a in value or ():
        n = normalize(a) if isinstance(a, str) and a else ""
        if n and n not in out:
            out.append(n)
    return out


def ibus_bindings(get=None):
    """{normalized accel: description} for IBus's emoji hotkeys.

    `get(key)` returns the raw value of a key in IBUS_EMOJI (or None if it doesn't exist);
    by default it reads gsettings, and returns nothing when IBus isn't installed.
    """
    if get is None:
        get = _ibus_reader()
        if get is None:
            return {}
    out = {}
    for key, desc in IBUS_KEYS:
        for n in accels(get(key)):
            out.setdefault(n, desc)
    return out


def without_accel(values, accel):
    """`values` (an IBus hotkey list) minus every entry that normalizes to `accel`, order kept."""
    accel = normalize(accel)
    return [v for v in values or () if not (isinstance(v, str) and v and normalize(v) == accel)]


def ibus_keys_holding(accel, get=None):
    """Names of the IBUS_EMOJI keys (hotkey, unicode-hotkey) whose list contains `accel`."""
    accel = normalize(accel)
    if not accel:
        return []
    if get is None:
        get = _ibus_reader()
        if get is None:
            return []
    return [key for key, _desc in IBUS_KEYS if accel in accels(get(key))]


def free_from_ibus(accel):
    """Remove `accel` from IBus's emoji hotkeys, keeping its other keys. Only call on user request.

    Returns the IBus keys that were changed (empty if IBus isn't installed or doesn't use it).
    """
    get = _ibus_reader()
    if get is None:
        return []
    s = Gio.Settings.new(IBUS_EMOJI)
    changed = []
    for key in ibus_keys_holding(accel, get):
        s.set_strv(key, without_accel(get(key), accel))
        changed.append(key)
    if changed:
        Gio.Settings.sync()
    return changed


def _ibus_reader():
    """get(key) over the real IBus emoji settings, or None when the schema isn't installed."""
    if not have_schema(IBUS_EMOJI):
        return None
    src = _schema_source().lookup(IBUS_EMOJI, True)
    s = Gio.Settings.new(IBUS_EMOJI)
    return lambda key: s.get_value(key).unpack() if src.has_key(key) else None


def drop_default_clashes(wanted, defaults, system, allowed=()):
    """Split `wanted` (see ShortcutManager.sync) into (kept, skipped).

    An action whose id is in `defaults` (it uses its built-in accel, not one the user chose)
    is skipped when that accel is already a system binding, unless the accel is in `allowed`;
    skipped is [(action_id, accel, description of the other binding)]. User-chosen accels are
    kept as is.
    """
    kept, skipped = {}, []
    for action_id, spec in wanted.items():
        accel = normalize(spec[1])
        clash = system.get(accel) if action_id in defaults and accel not in allowed else None
        if clash:
            skipped.append((action_id, accel, clash))
        else:
            kept[action_id] = spec
    return kept, skipped


def path_for(action_id):
    return PREFIX + action_id.replace(".", "-").replace("_", "-") + "/"


class ShortcutManager:
    def __init__(self, launcher):
        self.launcher = launcher     # list of argv words that start glasstoys
        self.ok = have_schema(MK)

    def command(self, module_id, action):
        return " ".join(self.launcher + ["run", module_id, action])

    def sync(self, wanted):
        """wanted: {action_id: (name, accel, module_id, action)}. Installs exactly those."""
        if not self.ok:
            return False
        mk = Gio.Settings.new(MK)
        paths = list(mk.get_strv("custom-keybindings"))
        keep = [p for p in paths if not p.startswith(PREFIX)]
        ours = []
        for action_id, (name, accel, module_id, action) in sorted(wanted.items()):
            accel = normalize(accel)
            if not accel:
                continue
            path = path_for(action_id)
            kb = Gio.Settings.new_with_path(MK + ".custom-keybinding", path)
            kb.set_string("name", f"{name} (GlassToys)")
            kb.set_string("command", self.command(module_id, action))
            kb.set_string("binding", accel)
            ours.append(path)
        for p in paths:
            if p.startswith(PREFIX) and p not in ours:
                kb = Gio.Settings.new_with_path(MK + ".custom-keybinding", p)
                for key in ("name", "command", "binding"):
                    kb.reset(key)
        new = keep + ours
        if new != paths:
            mk.set_strv("custom-keybindings", new)
        Gio.Settings.sync()
        return True

    def remove_all(self):
        return self.sync({})

    def installed(self):
        if not self.ok:
            return {}
        out = {}
        for p in Gio.Settings.new(MK).get_strv("custom-keybindings"):
            if p.startswith(PREFIX):
                kb = Gio.Settings.new_with_path(MK + ".custom-keybinding", p)
                out[p] = (kb.get_string("binding"), kb.get_string("command"))
        return out

    def system_bindings(self):
        """{normalized accel: description} for GNOME's own and other apps' shortcuts."""
        out = {}
        for schema in SYSTEM_SCHEMAS:
            if not have_schema(schema):
                continue
            s = Gio.Settings.new(schema)
            src = _schema_source().lookup(schema, True)
            for key in src.list_keys():
                if key in ("custom-keybindings",):
                    continue
                v = s.get_value(key)
                t = v.get_type_string()
                vals = v.unpack() if t in ("as", "s") else []
                if isinstance(vals, str):
                    vals = [vals]
                for a in vals:
                    n = normalize(a) if a else ""
                    if n:
                        out[n] = f"GNOME: {key.replace('-', ' ')}"
        for n, desc in ibus_bindings().items():
            out.setdefault(n, desc)
        if self.ok:
            for p in Gio.Settings.new(MK).get_strv("custom-keybindings"):
                if p.startswith(PREFIX):
                    continue
                kb = Gio.Settings.new_with_path(MK + ".custom-keybinding", p)
                n = normalize(kb.get_string("binding"))
                if n:
                    out[n] = f"Custom: {kb.get_string('name') or p.rstrip('/').rsplit('/', 1)[-1]}"
        return out
