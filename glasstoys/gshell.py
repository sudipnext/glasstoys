"""GNOME Wayland backend, through the GlassToys Shell Bridge extension.

GNOME on Wayland only lets the compositor capture the screen, move the pointer, type into other
apps, place their windows or see global input. The companion GNOME Shell extension
(shell-extension/glasstoys@sudipnext.github.io) offers exactly those operations over D-Bus, and
this module wraps them in the same shapes the rest of GlassToys already uses:

  ShellX11            drop-in for x11.X11 (pointer, warp, typing, clicks, cursor, window class)
  ShellInputListener  drop-in for x11.InputListener (button events, lone Ctrl taps, "a key")
  ShellScreen/Window  drop-ins for the parts of libwnck that GlassToys uses
  Frozen              a frozen screen frame held by GNOME Shell, read back tile by tile

GTK windows themselves keep running through Xwayland, so overlays can still be placed anywhere.
"""

import json
import os
import time

import gi

gi.require_version("Gdk", "3.0")
gi.require_version("GdkPixbuf", "2.0")
gi.require_version("Gtk", "3.0")
gi.require_version("Wnck", "3.0")
import cairo
from gi.repository import Gdk, GdkPixbuf, Gio, GLib, GObject, Gtk, Wnck

BUS_NAME = "io.github.sudipnext.GlassToys.Shell"
OBJECT_PATH = "/io/github/sudipnext/GlassToys/Shell"
IFACE = "io.github.sudipnext.GlassToys.Shell"
EXTENSION_UUID = "glasstoys@sudipnext.github.io"

MODIFIER_MASKS = {
    int(Gdk.ModifierType.SHIFT_MASK): ("Shift_L", "Shift_R"),
    int(Gdk.ModifierType.CONTROL_MASK): ("Control_L", "Control_R"),
    int(Gdk.ModifierType.MOD1_MASK): ("Alt_L", "Alt_R", "Meta_L", "Meta_R"),
    int(Gdk.ModifierType.MOD4_MASK): ("Super_L", "Super_R"),
    int(Gdk.ModifierType.SUPER_MASK): ("Super_L", "Super_R"),
    int(Gdk.ModifierType.MOD5_MASK): ("ISO_Level3_Shift",),
}
ANY_MODIFIER = 0
for _m in MODIFIER_MASKS:
    ANY_MODIFIER |= _m

WINDOW_TYPES = {
    "normal": Wnck.WindowType.NORMAL, "desktop": Wnck.WindowType.DESKTOP, "dock": Wnck.WindowType.DOCK,
    "dialog": Wnck.WindowType.DIALOG, "modal_dialog": Wnck.WindowType.DIALOG,
    "toolbar": Wnck.WindowType.TOOLBAR, "menu": Wnck.WindowType.MENU, "utility": Wnck.WindowType.UTILITY,
    "splashscreen": Wnck.WindowType.SPLASHSCREEN,
}


def log(*a):
    print("[glasstoys]", *a, flush=True)


def wayland_session():
    return os.environ.get("XDG_SESSION_TYPE", "").lower() == "wayland" or bool(os.environ.get("WAYLAND_DISPLAY"))


def runtime_dir():
    d = os.path.join(GLib.get_user_runtime_dir(), "glasstoys")
    os.makedirs(d, mode=0o700, exist_ok=True)
    return d


def extension_state():
    """'enabled', 'installed' (not active yet: log out and back in), or 'missing'."""
    if Bridge.get().ok:
        return "enabled"
    for base in (os.path.join(GLib.get_user_data_dir(), "gnome-shell", "extensions"),
                 "/usr/share/gnome-shell/extensions", "/usr/local/share/gnome-shell/extensions"):
        if os.path.isdir(os.path.join(base, EXTENSION_UUID)):
            return "installed"
    return "missing"


def ensure_xwayland_grabs():
    """Let GlassToys' full-screen overlays (Xwayland override-redirect windows) take the keyboard,
    so Esc, arrows and Enter reach them. This is the mechanism mutter provides for exactly this."""
    try:
        s = Gio.Settings.new("org.gnome.mutter.wayland")
        rules = list(s.get_strv("xwayland-grab-access-rules"))
        if "glasstoys" not in rules:
            s.set_strv("xwayland-grab-access-rules", rules + ["glasstoys"])
        if not s.get_boolean("xwayland-allow-grabs"):
            s.set_boolean("xwayland-allow-grabs", True)
    except Exception as e:      # schema missing on very old GNOME: overlays still work by mouse
        log("could not allow Xwayland keyboard grabs:", e)


class Bridge:
    """Session-bus client of the Shell Bridge extension (main thread only)."""

    _instance = None

    @classmethod
    def get(cls):
        if cls._instance is None:
            cls._instance = Bridge()
        return cls._instance

    def __init__(self):
        self.proxy = None
        self.info = {}
        self.kx = self.ky = 1.0         # X (Xwayland) pixels per stage pixel
        self.watching = {"windows": False, "keys": False, "buttons": False, "tap_key": "Control_L"}
        self.input_listeners = []
        self.window_listeners = []
        self.change_listeners = []
        self._pointer = (0.0, (0, 0, 0))
        self._sig = 0
        self._connect()
        self._watch = Gio.bus_watch_name(Gio.BusType.SESSION, BUS_NAME, Gio.BusNameWatcherFlags.NONE,
                                         self._appeared, self._vanished)

    # ── connection ──
    @property
    def ok(self):
        return self.proxy is not None

    def _connect(self):
        try:
            proxy = Gio.DBusProxy.new_for_bus_sync(
                Gio.BusType.SESSION,
                Gio.DBusProxyFlags.DO_NOT_LOAD_PROPERTIES | Gio.DBusProxyFlags.DO_NOT_AUTO_START,
                None, BUS_NAME, OBJECT_PATH, IFACE, None)
            if proxy.get_name_owner() is None:
                return False
            self.info = json.loads(proxy.call_sync("Hello", None, Gio.DBusCallFlags.NONE, 3000, None).unpack()[0])
        except GLib.Error as e:
            log("Shell Bridge extension isn't usable:", e.message)
            return False
        self.proxy = proxy
        self._sig = proxy.connect("g-signal", self._on_signal)
        screen = Gdk.Screen.get_default()
        sw, sh = self.info.get("stage") or [0, 0]
        if screen is not None and sw and sh:
            self.kx, self.ky = screen.get_width() / sw, screen.get_height() / sh
        self._push_watch()
        return True

    def _appeared(self, *_):
        if not self.ok and self._connect():
            for cb in list(self.change_listeners):
                cb(True)

    def _vanished(self, *_):
        if self.ok:
            self.proxy.disconnect(self._sig)
            self.proxy = None
            for cb in list(self.change_listeners):
                cb(False)

    # ── calls ──
    def call(self, method, sig=None, args=None, timeout=3000):
        if not self.ok:
            raise RuntimeError("the GlassToys Shell extension isn't running")
        params = GLib.Variant(sig, args) if sig else None
        res = self.proxy.call_sync(method, params, Gio.DBusCallFlags.NONE, timeout, None)
        return res.unpack() if res is not None else ()

    def call_async(self, method, sig=None, args=None, done=None, timeout=5000):
        if not self.ok:
            if done:
                done(None, RuntimeError("the GlassToys Shell extension isn't running"))
            return
        params = GLib.Variant(sig, args) if sig else None

        def finish(proxy, res):
            try:
                out = proxy.call_finish(res)
                out = out.unpack() if out is not None else ()
                err = None
            except GLib.Error as e:
                out, err = None, e
            if done:
                done(out, err)
        self.proxy.call(method, params, Gio.DBusCallFlags.NONE, timeout, None, finish)

    # ── coordinates (X pixels <-> stage pixels; identical unless Xwayland is scaled) ──
    def to_stage(self, x, y):
        return int(round(x / self.kx)), int(round(y / self.ky))

    def from_stage(self, x, y):
        return int(round(x * self.kx)), int(round(y * self.ky))

    # ── pointer and input ──
    def pointer(self):
        """(x, y, modifier mask) in X pixels; cached for a few ms so 60 fps loops stay cheap."""
        now = time.monotonic()
        if now - self._pointer[0] > 0.004:
            try:
                x, y, mods = self.call("Pointer", timeout=500)
                x, y = self.from_stage(x, y)
                self._pointer = (now, (x, y, mods))
            except (GLib.Error, RuntimeError):
                pass
        return self._pointer[1]

    def warp(self, x, y):
        self.call("WarpPointer", "(ii)", self.to_stage(x, y))
        self._pointer = (0.0, self._pointer[1])

    def watch(self, **kw):
        self.watching.update(kw)
        self._push_watch()

    def _push_watch(self):
        if not self.ok:
            return
        w = self.watching
        try:
            self.call("Watch", "(bbbs)", (w["windows"], w["keys"], w["buttons"], w["tap_key"]))
        except GLib.Error as e:
            log("Shell Bridge watch failed:", e.message)

    def _on_signal(self, _proxy, _sender, signal, params):
        args = params.unpack()
        if signal == "InputEvent":
            for cb in list(self.input_listeners):
                cb(*args)
        elif signal == "WindowEvent":
            for cb in list(self.window_listeners):
                cb(*args)

    # ── screen capture ──
    def screenshot(self, x=0, y=0, w=None, h=None, scale=1.0):
        """A live capture as a GdkPixbuf in X pixels; `scale` < 1 gives a smaller, cheaper image."""
        path = os.path.join(runtime_dir(), f"shot-{os.getpid()}-{time.monotonic_ns()}.png")
        sx, sy = self.to_stage(x, y)
        sw, sh = self.to_stage(w, h) if w and h else (0, 0)
        try:
            self.call("Screenshot", "(iiiids)", (sx, sy, sw, sh, float(scale), path), timeout=10000)
            return GdkPixbuf.Pixbuf.new_from_file(path)
        finally:
            try:
                os.unlink(path)
            except OSError:
                pass


# ── input and the X11-shaped helper ─────────────────────────────────────────────────────────────

class ShellX11:
    """Implements the parts of x11.X11 that modules use, on GNOME Wayland."""

    TERMINALS = ("gnome-terminal", "kgx", "ptyxis", "console", "tilix", "terminator", "kitty", "alacritty",
                 "wezterm", "konsole", "xfce4-terminal", "foot", "guake", "tilda", "terminology",
                 "lxterminal", "mate-terminal", "qterminal", "sakura", "blackbox", "xterm", "urxvt",
                 "rxvt", "st-256color", "ghostty", "contour", "termite", "tabby", "hyper", "warp")
    MODIFIERS = ("Super_L", "Super_R", "Alt_L", "Alt_R", "Shift_L", "Shift_R", "Control_L",
                 "Control_R", "Meta_L", "Meta_R", "ISO_Level3_Shift")

    def __init__(self, bridge):
        self.bridge = bridge
        self._cursor_hidden = False

    @property
    def ok(self):
        return self.bridge.ok

    # ── windows ──
    def _info(self, win):
        if not win:
            return None
        w = screen().get(win)
        if w is not None:
            return w.info
        try:
            return json.loads(self.bridge.call("WindowAction", "(tss)", (int(win), "info", ""))[0])
        except (GLib.Error, RuntimeError):
            return None

    def active_window(self):
        w = screen().get_active_window()
        return w.get_xid() if w is not None else 0

    def window_class(self, win):
        info = self._info(win)
        if not info:
            return "", ""
        return ((info.get("wm_class_instance") or info.get("app_id") or "").lower(),
                (info.get("wm_class") or info.get("app_id") or "").lower())

    def window_pid(self, win):
        info = self._info(win)
        return int(info.get("pid") or 0) if info else 0

    def frame_extents(self, win):
        return 0, 0, 0, 0           # GNOME reports frame rects without client-side shadows

    def set_opacity(self, win, frac):
        self.bridge.call("WindowAction", "(tss)", (int(win), "set_opacity", json.dumps({"value": frac})))
        w = screen().get(win)
        if w is not None:
            w.info["opacity"] = frac

    def get_opacity(self, win):
        info = self._info(win)
        return float(info.get("opacity", 1.0)) if info else 1.0

    # ── pointer ──
    def pointer(self):
        return self.bridge.pointer()

    def warp(self, x, y):
        self.bridge.warp(x, y)

    def hide_cursor(self, hide=True):
        if hide == self._cursor_hidden:
            return
        try:
            self.bridge.call("SetCursorHidden", "(b)", (bool(hide),))
            self._cursor_hidden = hide
        except (GLib.Error, RuntimeError):
            pass

    def click(self, button=1):
        self.bridge.call("Click", "(u)", (int(button),))

    # ── keyboard ──
    def keycode(self, name):
        """Key *values* stand in for key codes here; they only need to be consistent."""
        return Gdk.keyval_from_name(name)

    def keys_down(self):
        mods = self.bridge.pointer()[2]
        return {self.keycode(n) for mask, names in MODIFIER_MASKS.items() if mods & mask for n in names}

    def modifiers_down(self):
        return sorted(self.keys_down())

    def release_modifiers(self):
        pass                        # we wait for the user to let go instead (see send_combo)

    def send_combo(self, *names):
        """Press and release a key combination once the user has let go of their own modifiers
        (otherwise e.g. the Super of the hotkey would turn Ctrl+V into Super+Ctrl+V)."""
        keyvals = [self.keycode(n) for n in names]
        start = time.monotonic()

        def attempt():
            if self.bridge.pointer()[2] & ANY_MODIFIER and time.monotonic() - start < 1.5:
                return True
            try:
                self.bridge.call("Keys", "(au)", (keyvals,))
            except (GLib.Error, RuntimeError) as e:
                log("typing failed:", e)
            return False
        if attempt():
            GLib.timeout_add(20, attempt)
        return True

    def is_terminal(self, win=None):
        name, cls = self.window_class(win or self.active_window())
        both = f"{name}.{cls}"
        return any(t in both for t in self.TERMINALS)

    def paste(self, win=None):
        if self.is_terminal(win):
            return self.send_combo("Control_L", "Shift_L", "v")
        return self.send_combo("Control_L", "v")

    def copy(self, win=None):
        if self.is_terminal(win):
            return self.send_combo("Control_L", "Shift_L", "c")
        return self.send_combo("Control_L", "c")

    # ── focus for our own windows ──
    def focus_own(self, gdk_window):
        """Give one of GlassToys' Xwayland windows the focus (Wayland ignores self-activation)."""
        try:
            xid = gdk_window.get_xid()
        except AttributeError:
            return
        self.bridge.call_async("FocusX11", "(u)", (xid,))


class ShellInputListener:
    """Same interface as x11.InputListener. Reports mouse buttons, lone taps of the
    locate-pointer key (Ctrl) and anonymous "a key was pressed" events (code 0)."""

    def __init__(self, bridge, dispatch):
        self.bridge = bridge
        self.dispatch = dispatch
        self.running = True
        self.want_keys = self.want_buttons = False
        bridge.input_listeners.append(self._on_event)

    def start(self):
        pass

    def set_interest(self, keys, buttons):
        self.want_keys, self.want_buttons = bool(keys), bool(buttons)
        self.bridge.watch(keys=self.want_keys, buttons=self.want_buttons)

    def set_tap_key(self, name):
        if name != self.bridge.watching.get("tap_key"):
            self.bridge.watch(tap_key=name)

    def _on_event(self, kind, code, pressed):
        if (kind == "key" and self.want_keys) or (kind == "button" and self.want_buttons):
            self.dispatch(kind, code, pressed)


# ── a libwnck lookalike ─────────────────────────────────────────────────────────────────────────

class ShellWorkspace:
    def __init__(self, number):
        self.number = number

    def get_number(self):
        return self.number

    def get_name(self):
        return f"Workspace {self.number + 1}"

    def __eq__(self, other):
        return isinstance(other, ShellWorkspace) and other.number == self.number

    def __ne__(self, other):
        return not self == other

    def __hash__(self):
        return hash(("ws", self.number))


_icon_cache = {}


class ShellWindow(GObject.Object):
    __gsignals__ = {
        "geometry-changed": (GObject.SignalFlags.RUN_FIRST, None, ()),
        "state-changed": (GObject.SignalFlags.RUN_FIRST, None, (GObject.TYPE_UINT, GObject.TYPE_UINT)),
        "name-changed": (GObject.SignalFlags.RUN_FIRST, None, ()),
        "workspace-changed": (GObject.SignalFlags.RUN_FIRST, None, ()),
        "class-changed": (GObject.SignalFlags.RUN_FIRST, None, ()),
        "icon-changed": (GObject.SignalFlags.RUN_FIRST, None, ()),
    }

    def __init__(self, bridge, info):
        super().__init__()
        self.bridge = bridge
        self.info = info

    # updates from the shell
    def _state_bits(self, i=None):
        i = i or self.info
        s = 0
        if i.get("minimized"):
            s |= int(Wnck.WindowState.MINIMIZED)
        if i.get("maximized"):
            s |= int(Wnck.WindowState.MAXIMIZED_HORIZONTALLY | Wnck.WindowState.MAXIMIZED_VERTICALLY)
        if i.get("fullscreen"):
            s |= int(Wnck.WindowState.FULLSCREEN)
        if i.get("above"):
            s |= int(Wnck.WindowState.ABOVE)
        if i.get("sticky"):
            s |= int(Wnck.WindowState.STICKY)
        if i.get("skip_taskbar"):
            s |= int(Wnck.WindowState.SKIP_TASKLIST)
        return s

    def update(self, info):
        old, self.info = self.info, info
        if any(old.get(k) != info.get(k) for k in ("x", "y", "width", "height")):
            self.emit("geometry-changed")
        before, after = self._state_bits(old), self._state_bits(info)
        if before != after:
            self.emit("state-changed", before ^ after, after)
        if old.get("title") != info.get("title"):
            self.emit("name-changed")
        if old.get("workspace") != info.get("workspace") or old.get("sticky") != info.get("sticky"):
            self.emit("workspace-changed")
        if old.get("wm_class") != info.get("wm_class") or old.get("app_id") != info.get("app_id"):
            self.emit("class-changed")

    def _act(self, action, **args):
        try:
            self.bridge.call("WindowAction", "(tss)", (self.get_xid(), action, json.dumps(args) if args else ""))
        except GLib.Error as e:
            log(f"window {action} failed:", e.message)

    # queries
    def get_xid(self):
        return int(self.info["id"])

    def get_name(self):
        return self.info.get("title") or ""

    def get_pid(self):
        return int(self.info.get("pid") or 0)

    def get_class_group_name(self):
        return self.info.get("wm_class") or self.info.get("app_id") or ""

    def get_class_instance_name(self):
        return self.info.get("wm_class_instance") or self.info.get("wm_class") or ""

    def get_app_id(self):
        return self.info.get("app_id") or ""

    def get_window_type(self):
        return WINDOW_TYPES.get(self.info.get("type"), Wnck.WindowType.NORMAL)

    def get_state(self):
        return self._state_bits()

    def is_skip_tasklist(self):
        return bool(self.info.get("skip_taskbar"))

    def is_skip_pager(self):
        return bool(self.info.get("skip_taskbar"))

    def is_minimized(self):
        return bool(self.info.get("minimized"))

    def is_maximized(self):
        return bool(self.info.get("maximized"))

    def is_fullscreen(self):
        return bool(self.info.get("fullscreen"))

    def is_above(self):
        return bool(self.info.get("above"))

    def is_pinned(self):
        return bool(self.info.get("sticky"))

    is_sticky = is_pinned

    def is_active(self):
        return screen().focus_id == self.get_xid()

    def get_workspace(self):
        ws = self.info.get("workspace", -1)
        return None if self.is_pinned() or ws is None or ws < 0 else ShellWorkspace(ws)

    def is_on_workspace(self, ws):
        return self.is_pinned() or (ws is not None and self.info.get("workspace") == ws.get_number())

    def is_visible_on_workspace(self, ws):
        return not self.is_minimized() and self.is_on_workspace(ws)

    def get_geometry(self):
        i = self.info
        x, y = self.bridge.from_stage(i["x"], i["y"])
        w, h = self.bridge.from_stage(i["width"], i["height"])
        return x, y, w, h

    get_client_window_geometry = get_geometry

    def get_icon(self):
        key = self.get_app_id() or self.get_class_group_name().lower()
        if key in _icon_cache:
            return _icon_cache[key]
        pb = None
        info = None
        if self.get_app_id():
            info = Gio.DesktopAppInfo.new(self.get_app_id())
        if info is None:
            from . import wm
            info = wm.desktop_app_for(self)
        gicon = info.get_icon() if info is not None else None
        theme = Gtk.IconTheme.get_default()
        try:
            if gicon is not None:
                ii = theme.lookup_by_gicon(gicon, 48, Gtk.IconLookupFlags.FORCE_SIZE)
                pb = ii.load_icon() if ii is not None else None
            if pb is None:
                pb = theme.load_icon("application-x-executable", 48, Gtk.IconLookupFlags.FORCE_SIZE)
        except GLib.Error:
            pb = None
        _icon_cache[key] = pb
        return pb

    get_mini_icon = get_icon

    # actions (timestamps are accepted for libwnck compatibility and ignored)
    def activate(self, _timestamp=0):
        self._act("activate")

    def activate_transient(self, _timestamp=0):
        self._act("activate")

    def close(self, _timestamp=0):
        self._act("close")

    def minimize(self):
        self._act("minimize")

    def unminimize(self, _timestamp=0):
        self._act("unminimize")

    def maximize(self):
        self._act("maximize")

    def unmaximize(self):
        self._act("unmaximize")

    def set_fullscreen(self, on):
        self._act("fullscreen", on=bool(on))

    def make_above(self):
        self._act("above", on=True)
        self.info["above"] = True

    def unmake_above(self):
        self._act("above", on=False)
        self.info["above"] = False

    def pin(self):
        self._act("workspace", index=-1)

    def unpin(self):
        ws = screen().get_active_workspace()
        self._act("workspace", index=ws.get_number() if ws else 0)

    def move_to_workspace(self, ws):
        self._act("workspace", index=ws.get_number())

    def set_geometry(self, _gravity, _mask, x, y, w, h):
        sx, sy = self.bridge.to_stage(x, y)
        sw, sh = self.bridge.to_stage(w, h)
        self._act("move_resize", x=sx, y=sy, width=max(1, sw), height=max(1, sh))


class ShellScreen(GObject.Object):
    __gsignals__ = {
        "window-opened": (GObject.SignalFlags.RUN_FIRST, None, (GObject.TYPE_PYOBJECT,)),
        "window-closed": (GObject.SignalFlags.RUN_FIRST, None, (GObject.TYPE_PYOBJECT,)),
        "active-window-changed": (GObject.SignalFlags.RUN_FIRST, None, (GObject.TYPE_PYOBJECT,)),
        "active-workspace-changed": (GObject.SignalFlags.RUN_FIRST, None, (GObject.TYPE_PYOBJECT,)),
        "window-stacking-changed": (GObject.SignalFlags.RUN_FIRST, None, ()),
    }

    def __init__(self, bridge):
        super().__init__()
        self.bridge = bridge
        self.windows = {}           # id -> ShellWindow
        self.order = []             # ids, bottom to top
        self.focus_id = 0
        self.workspace = 0
        self.n_workspaces = 1
        bridge.window_listeners.append(self._on_event)
        bridge.change_listeners.append(lambda ok: ok and self.refresh())
        bridge.watch(windows=True)
        self.refresh()

    def refresh(self):
        try:
            data = json.loads(self.bridge.call("ListWindows")[0])
        except (GLib.Error, RuntimeError):
            return
        seen = []
        for info in data["windows"]:
            wid = int(info["id"])
            seen.append(wid)
            if wid in self.windows:
                self.windows[wid].update(info)
            else:
                self.windows[wid] = ShellWindow(self.bridge, info)
        for wid in [w for w in self.windows if w not in seen]:
            self.windows.pop(wid)
        self.order = seen
        self.focus_id = int(data.get("focus") or 0)
        self.workspace = int(data.get("workspace") or 0)
        self.n_workspaces = int(data.get("n_workspaces") or 1)

    def _on_event(self, kind, wid, data):
        wid = int(wid)
        if kind == "opened":
            info = json.loads(data)
            if wid in self.windows:
                self.windows[wid].update(info)
                return
            w = ShellWindow(self.bridge, info)
            self.windows[wid] = w
            self.order.append(wid)
            self.emit("window-opened", w)
        elif kind == "closed":
            w = self.windows.pop(wid, None)
            if wid in self.order:
                self.order.remove(wid)
            if w is not None:
                self.emit("window-closed", w)
        elif kind == "changed":
            w = self.windows.get(wid)
            if w is not None:
                w.update(json.loads(data))
        elif kind == "focus":
            prev = self.windows.get(self.focus_id)
            self.focus_id = wid
            if wid in self.order:           # the focused window is raised to the top
                self.order.remove(wid)
                self.order.append(wid)
            self.emit("active-window-changed", prev)
        elif kind == "workspace":
            prev = ShellWorkspace(self.workspace)
            self.workspace = wid
            self.n_workspaces = int(json.loads(data or "{}").get("n_workspaces", self.n_workspaces))
            self.emit("active-workspace-changed", prev)

    # libwnck API
    def force_update(self):
        pass

    def get(self, wid):
        return self.windows.get(int(wid)) if wid else None

    def get_windows(self):
        return [self.windows[i] for i in self.order if i in self.windows]

    def get_windows_stacked(self):
        self.refresh()              # stacking isn't streamed: ask for it (sub-millisecond)
        return self.get_windows()

    def get_active_window(self):
        return self.windows.get(self.focus_id)

    def get_active_workspace(self):
        return ShellWorkspace(self.workspace)

    def get_workspace(self, n):
        return ShellWorkspace(n) if 0 <= n < self.n_workspaces else None

    def get_workspaces(self):
        return [ShellWorkspace(n) for n in range(self.n_workspaces)]

    def get_workspace_count(self):
        return self.n_workspaces


_screen = None


def screen():
    global _screen
    if _screen is None:
        _screen = ShellScreen(Bridge.get())
    return _screen


def active():
    """True when GlassToys should use this backend (Wayland session with the extension running)."""
    return wayland_session() and Bridge.get().ok


# ── frozen frames ───────────────────────────────────────────────────────────────────────────────

class Frozen:
    """A frozen copy of the whole screen, held by GNOME Shell.

    It shows up instantly beneath a transparent overlay window (`show_under`), can be panned and
    zoomed by the compositor (`set_view`), and its pixels arrive in tiles: `surface` starts fully
    transparent (so drawing it is harmless: the frozen frame shows through) and fills in as tiles
    load, the ones around the pointer first. `ensure()` loads a region right away.
    """

    TILE = 256

    def __init__(self, bridge, sw, sh):
        self.bridge = bridge
        self.sw, self.sh = sw, sh
        self.handle = bridge.call("Freeze", timeout=5000)[0]
        self.surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, sw, sh)
        self.tiles = {}             # (tx, ty) -> (pixels, rowstride, n_channels, x0, y0)
        self.released = False
        self._busy = False
        self._queue = []
        self._on_tile = None
        self._view = None

    def show_under(self, gdk_window, done=None):
        try:
            xid = gdk_window.get_xid()
        except AttributeError:
            return
        self.bridge.call_async("FreezeShow", "(uu)", (self.handle, xid),
                               lambda out, err: done and done(bool(out and out[0])))

    def set_view(self, scale, x, y, smooth=True):
        view = (round(scale, 4), round(x, 2), round(y, 2), bool(smooth))
        if view == self._view or self.released:
            return
        self._view = view
        sx, sy = x / self.bridge.kx, y / self.bridge.ky
        self.bridge.call_async("FreezeView", "(udddb)", (self.handle, float(scale), sx, sy, bool(smooth)))

    # ── pixels ──
    def _tile_rect(self, tx, ty):
        x, y = tx * self.TILE, ty * self.TILE
        return x, y, min(self.TILE, self.sw - x), min(self.TILE, self.sh - y)

    def _export(self, x, y, w, h, path):
        sx, sy = self.bridge.to_stage(x, y)
        sw, sh = self.bridge.to_stage(w, h)
        return (self.handle, sx, sy, max(1, sw), max(1, sh), path)

    def _load_file(self, path, w, h):
        pb = GdkPixbuf.Pixbuf.new_from_file(path)
        if (pb.get_width(), pb.get_height()) != (w, h):
            pb = pb.scale_simple(w, h, GdkPixbuf.InterpType.BILINEAR)
        return pb

    def _store(self, key, pb):
        x, y, w, h = self._tile_rect(*key)
        self.tiles[key] = (pb.get_pixels(), pb.get_rowstride(), pb.get_n_channels(), x, y)
        cr = cairo.Context(self.surface)
        Gdk.cairo_set_source_pixbuf(cr, pb, x, y)
        cr.set_operator(cairo.OPERATOR_SOURCE)
        cr.rectangle(x, y, w, h)
        cr.fill()
        self.surface.flush()

    def _path(self, tag):
        return os.path.join(runtime_dir(), f"frozen-{os.getpid()}-{self.handle}-{tag}.png")

    def _load_tile_sync(self, key):
        x, y, w, h = self._tile_rect(*key)
        path = self._path(f"{key[0]}x{key[1]}")
        try:
            self.bridge.call("FreezeExport", "(uiiiis)", self._export(x, y, w, h, path), timeout=5000)
            self._store(key, self._load_file(path, w, h))
        finally:
            _unlink(path)

    def ensure(self, x, y, w, h):
        """Make sure the pixels of a region are in `surface` (loads missing tiles now)."""
        if self.released:
            return
        x0, y0 = max(0, int(x)) // self.TILE, max(0, int(y)) // self.TILE
        x1 = min(self.sw - 1, int(x + w)) // self.TILE
        y1 = min(self.sh - 1, int(y + h)) // self.TILE
        for ty in range(y0, y1 + 1):
            for tx in range(x0, x1 + 1):
                if (tx, ty) not in self.tiles:
                    try:
                        self._load_tile_sync((tx, ty))
                    except (GLib.Error, RuntimeError) as e:
                        log("frozen tile failed:", e)
                        return

    def color_at(self, x, y):
        x = max(0, min(self.sw - 1, int(x)))
        y = max(0, min(self.sh - 1, int(y)))
        key = (x // self.TILE, y // self.TILE)
        if key not in self.tiles:
            self.ensure(x, y, 1, 1)
        if key not in self.tiles:
            return 0, 0, 0
        pixels, stride, n, x0, y0 = self.tiles[key]
        o = (y - y0) * stride + (x - x0) * n
        return pixels[o], pixels[o + 1], pixels[o + 2]

    def region(self, x, y, w, h):
        """A GdkPixbuf of one region of the frozen frame (one export, exact size)."""
        x, y = max(0, int(x)), max(0, int(y))
        w, h = max(1, min(int(w), self.sw - x)), max(1, min(int(h), self.sh - y))
        path = self._path(f"r{time.monotonic_ns()}")
        try:
            self.bridge.call("FreezeExport", "(uiiiis)", self._export(x, y, w, h, path), timeout=15000)
            return self._load_file(path, w, h)
        finally:
            _unlink(path)

    def full(self):
        return self.region(0, 0, self.sw, self.sh)

    def load_all_async(self, on_tile=None, center=None):
        """Fetch every tile in the background, nearest to `center` first."""
        self._on_tile = on_tile
        cx, cy = center or (self.sw / 2, self.sh / 2)
        keys = [(tx, ty) for ty in range((self.sh + self.TILE - 1) // self.TILE)
                for tx in range((self.sw + self.TILE - 1) // self.TILE)]
        keys.sort(key=lambda k: (k[0] * self.TILE + self.TILE / 2 - cx) ** 2 +
                  (k[1] * self.TILE + self.TILE / 2 - cy) ** 2)
        self._queue = keys
        self._next()

    def _next(self):
        if self._busy or self.released:
            return
        while self._queue and self._queue[0] in self.tiles:
            self._queue.pop(0)
        if not self._queue:
            return
        key = self._queue.pop(0)
        x, y, w, h = self._tile_rect(*key)
        path = self._path(f"{key[0]}x{key[1]}a")
        self._busy = True

        def done(_out, err):
            self._busy = False
            if not self.released and err is None and key not in self.tiles:
                try:
                    self._store(key, self._load_file(path, w, h))
                    if self._on_tile:
                        self._on_tile(x, y, w, h)
                except GLib.Error:
                    pass
            _unlink(path)
            if not self.released:
                GLib.idle_add(lambda: (self._next(), False)[1], priority=GLib.PRIORITY_LOW)
        self.bridge.call_async("FreezeExport", "(uiiiis)", self._export(x, y, w, h, path), done)

    def release(self):
        if self.released:
            return
        self.released = True
        self._queue = []
        self.bridge.call_async("FreezeRelease", "(u)", (self.handle,))


def _unlink(path):
    try:
        os.unlink(path)
    except OSError:
        pass
