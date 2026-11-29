"""Settings storage: one JSON file, sections for general settings, each module and shortcuts."""

import copy
import json
import os
import tempfile

CONFIG_DIR = os.path.join(os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config"), "glasstoys")
DATA_DIR = os.path.join(os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share"), "glasstoys")
CACHE_DIR = os.path.join(os.environ.get("XDG_CACHE_HOME") or os.path.expanduser("~/.cache"), "glasstoys")
CONFIG_FILE = os.path.join(CONFIG_DIR, "settings.json")

GENERAL_DEFAULTS = {
    "theme": "system",            # system | dark | light
    "accent": "#0A84FF",
    "transparency": 0.55,         # 0 = clear glass, 1 = solid
    "reduce_transparency": False,
    "animations": True,
    "autostart": True,
    "show_tray": True,
    "osd": True,
}


def ensure_dirs():
    for d in (CONFIG_DIR, DATA_DIR, CACHE_DIR):
        os.makedirs(d, exist_ok=True)


def atomic_write_json(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path), prefix=".tmp-")
    with os.fdopen(fd, "w") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
    os.replace(tmp, path)


def load_json(path, default):
    try:
        with open(path) as f:
            return json.load(f)
    except (OSError, ValueError):
        return copy.deepcopy(default)


class Config:
    """Holds all settings. `defaults` are registered by modules; stored values override them."""

    def __init__(self, path=CONFIG_FILE, scheduler=None):
        self.path = path
        self.scheduler = scheduler      # callable(delay_ms, fn) for debounced saving
        self.data = load_json(path, {})
        for key in ("general", "modules", "shortcuts"):
            self.data.setdefault(key, {})
        self.defaults = {"general": dict(GENERAL_DEFAULTS)}
        self.listeners = {}
        self._save_pending = False

    # sections are "general" or a module id
    def _store(self, section):
        if section == "general":
            return self.data["general"]
        return self.data["modules"].setdefault(section, {})

    def register_defaults(self, section, defaults):
        self.defaults.setdefault(section, {}).update(defaults)

    def get(self, section, key, default=None):
        store = self._store(section)
        if key in store:
            return store[key]
        d = self.defaults.get(section, {})
        if key in d:
            return copy.deepcopy(d[key])
        return default

    def set(self, section, key, value, notify=True):
        store = self._store(section)
        if store.get(key, object()) == value:
            return
        store[key] = value
        self.save_later()
        if notify:
            for cb in list(self.listeners.get(section, [])) + list(self.listeners.get("*", [])):
                try:
                    cb(section, key, value)
                except Exception as e:     # a bad listener must not break saving
                    print("config listener error:", e, flush=True)

    def reset(self, section, key):
        self._store(section).pop(key, None)
        self.save_later()
        value = self.get(section, key)
        for cb in list(self.listeners.get(section, [])) + list(self.listeners.get("*", [])):
            cb(section, key, value)

    def listen(self, section, cb):
        self.listeners.setdefault(section, []).append(cb)

    # shortcuts: "module.action" -> accelerator string ("" = disabled)
    def shortcut(self, action_id, default=""):
        return self.data["shortcuts"].get(action_id, default)

    def set_shortcut(self, action_id, accel):
        self.data["shortcuts"][action_id] = accel
        self.save_later()

    def save_later(self):
        if self.scheduler is None:
            self.save()
            return
        if not self._save_pending:
            self._save_pending = True
            self.scheduler(400, self._flush)

    def _flush(self):
        self._save_pending = False
        self.save()
        return False

    def save(self):
        atomic_write_json(self.path, self.data)
