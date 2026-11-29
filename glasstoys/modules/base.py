"""Module base class and the declarative settings schema the settings window renders."""


class Field:
    kind = "field"

    def __init__(self, key, label, default=None, desc=None, when=None, **opts):
        self.key, self.label, self.default, self.desc = key, label, default, desc
        self.when = when or {}        # {other_key: value or tuple of values} -> only shown then
        self.opts = opts


class Switch(Field):
    kind = "switch"


class Choice(Field):
    """opts: options=[(value, label)], style='combo'|'segmented'."""
    kind = "choice"


class Number(Field):
    """opts: min, max, step=1, digits=0, unit=''."""
    kind = "number"


class Slider(Field):
    """opts: min, max, step, digits, unit, marks."""
    kind = "slider"


class Color(Field):
    """Hex colour, '#RRGGBB' or '#RRGGBBAA' when opts alpha=True."""
    kind = "color"


class Text(Field):
    """opts: placeholder, mono, multiline."""
    kind = "text"


class Path(Field):
    """opts: folder=True|False, filters=[(name, pattern)]."""
    kind = "path"


class Lines(Field):
    """A list of strings edited as one-per-line text."""
    kind = "lines"


class DateTime(Field):
    """ISO datetime string 'YYYY-MM-DDTHH:MM'."""
    kind = "datetime"


class Info:
    kind = "info"

    def __init__(self, text, style="info", when=None):
        self.text, self.style, self.when = text, style, when or {}
        self.key = None


class Group:
    def __init__(self, title, fields, desc=None, when=None):
        self.title, self.fields, self.desc, self.when = title, fields, desc, when or {}


class Action:
    """Something a global shortcut (or the tray, or the launcher) can trigger."""

    def __init__(self, id, label, default="", desc=None, launcher=True, icon=None):
        self.id, self.label, self.default, self.desc = id, label, default, desc
        self.launcher, self.icon = launcher, icon


class Module:
    id = ""
    name = ""
    icon = "applications-utilities-symbolic"
    gradient = "blue"
    summary = ""          # one line for cards
    description = ""      # paragraph for the module page
    enabled_by_default = True
    needs_x11 = True
    actions = []

    def __init__(self, app):
        self.app = app
        self.config = app.config
        self.running = False
        defaults = {"enabled": self.enabled_by_default}
        for group in self.schema():
            for f in group.fields:
                if getattr(f, "key", None):
                    defaults[f.key] = f.default
        defaults.update(self.extra_defaults())
        self.config.register_defaults(self.id, defaults)
        self.config.listen(self.id, self._on_config)

    # ── to override ──
    def schema(self):
        return []

    def extra_defaults(self):
        """Defaults for settings edited by custom UI rather than the schema."""
        return {}

    def start(self):
        pass

    def stop(self):
        pass

    def on_setting(self, key, value):
        pass

    def extra_page(self):
        """Optional custom widget appended to the module's settings page."""
        return None

    def status(self):
        """Short live status for the dashboard (e.g. 'Awake for 42 min'), or None."""
        return None

    def tray_items(self):
        return []

    def launcher_items(self):
        """Extra launcher entries: list of (title, subtitle, icon, callback)."""
        return []

    def check(self):
        """Return a list of human-readable problems (missing tools...)."""
        return []

    # ── helpers ──
    @property
    def enabled(self):
        return bool(self.config.get(self.id, "enabled"))

    def s(self, key):
        return self.config.get(self.id, key)

    def set(self, key, value):
        self.config.set(self.id, key, value)

    def osd(self, *a, **kw):
        kw.setdefault("icon", self.icon)
        kw.setdefault("gradient", self.gradient)
        self.app.osd.show(*a, **kw)

    def action(self, action_id):
        for a in self.actions:
            if a.id == action_id:
                return a
        return None

    def run_action(self, action, args=None):
        fn = getattr(self, "do_" + action.replace("-", "_"), None)
        if fn is None:
            raise ValueError(f"{self.name} has no action '{action}'")
        return fn(**(args or {}))

    def _on_config(self, _section, key, value):
        if key == "enabled":
            self.app.set_module_enabled(self, bool(value))
            return
        if self.running:
            self.on_setting(key, value)
