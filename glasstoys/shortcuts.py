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
        if self.ok:
            for p in Gio.Settings.new(MK).get_strv("custom-keybindings"):
                if p.startswith(PREFIX):
                    continue
                kb = Gio.Settings.new_with_path(MK + ".custom-keybinding", p)
                n = normalize(kb.get_string("binding"))
                if n:
                    out[n] = f"Custom: {kb.get_string('name') or p.rstrip('/').rsplit('/', 1)[-1]}"
        return out
