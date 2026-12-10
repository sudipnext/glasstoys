"""The GlassToys daemon: one GTK process hosting every module, driven over a Unix socket."""

import json
import os
import shlex
import signal
import socket
import sys
import traceback

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, GLib, GObject, Gtk

from . import APP_NAME, __version__, client, glass, gshell, tray
from .config import Config, ensure_dirs
from .modules import load_all
from .shortcuts import ShortcutManager, drop_default_clashes, free_from_ibus, ibus_bindings, normalize
from .x11 import X11, InputListener, session_is_x11

PKG_PARENT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
AUTOSTART = os.path.join(os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config"),
                         "autostart", "glasstoys.desktop")


def log(*a):
    print("[glasstoys]", *a, flush=True)


def launcher_argv():
    """How shortcuts, autostart and desktop entries start GlassToys."""
    local = os.path.expanduser("~/.local/bin/glasstoys")
    if os.access(local, os.X_OK):
        return [local]
    return [sys.executable, os.path.join(PKG_PARENT, "bin", "glasstoys")]


class App:
    def __init__(self):
        ensure_dirs()
        # x11_session means "the full toolset works": a real X11 session, or GNOME on Wayland with
        # the GlassToys Shell Bridge extension doing what Wayland doesn't let apps do themselves
        self.wayland = not session_is_x11() and gshell.wayland_session()
        self.bridge = gshell.Bridge.get() if self.wayland else None
        self.x11_session = not self.wayland or self.bridge.ok
        self.config = Config(scheduler=lambda ms, fn: GLib.timeout_add(ms, fn))
        self.theme = glass.init_theme(self.config)
        self.input_subs = {"key": [], "button": []}
        if self.wayland and self.bridge.ok:
            self.x11 = gshell.ShellX11(self.bridge)
            self.input = gshell.ShellInputListener(self.bridge, self._from_input_thread)
        else:
            self.x11 = X11()
            self.input = InputListener(self._from_input_thread)
        self.input.start()
        if self.wayland:
            gshell.ensure_xwayland_grabs()
            self.bridge.change_listeners.append(self._bridge_changed)
            GObject.add_emission_hook(Gtk.Window, "map-event", self._focus_mapped)
        self.osd = glass.Osd(self.config)
        self.shortcuts = ShortcutManager([shlex.quote(a) for a in launcher_argv()])
        self._logged_clashes = set()   # (action_id, accel) of defaults left unbound, logged once
        self.settings_window = None
        self.tray = None
        self.modules = []
        for cls in load_all():
            try:
                self.modules.append(cls(self))
            except Exception:
                log(f"failed to load module {cls.__name__}:\n{traceback.format_exc()}")
        self.by_id = {m.id: m for m in self.modules}
        self.config.listen("general", self._on_general)
        self._server = None
        self.startup_id = None

    # ── lifecycle ─────────────────────────────────────────────────────
    def run(self):
        if not self._listen():
            log("another GlassToys daemon is already running")
            return 1
        for m in self.modules:
            if m.enabled and (self.x11_session or not m.needs_x11):
                self._start_module(m)
        self.sync_shortcuts()
        self.update_autostart()
        if self.config.get("general", "show_tray"):
            self.start_tray()
        for sig in (signal.SIGINT, signal.SIGTERM):
            GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, sig, self.quit)
        if not self.config.data.get("_welcomed"):
            self.config.data["_welcomed"] = True
            self.config.save_later()
            GLib.timeout_add(600, lambda: (self.show_settings("dashboard"), False)[1])
        elif not self.x11_session:
            GLib.timeout_add(600, lambda: (self.show_settings("general"), False)[1])
        log(f"{APP_NAME} {__version__} running ({len(self.modules)} modules, {self.backend_name()})")
        Gtk.main()
        return 0

    def backend_name(self):
        if not self.wayland:
            return "X11"
        if self.x11_session:
            return "GNOME Wayland with the Shell Bridge"
        return "Wayland without the GlassToys Shell extension: most modules disabled"

    def _bridge_changed(self, ok):
        """The Shell Bridge extension appeared (e.g. enabled after GlassToys started)."""
        if not ok or self.x11_session:
            if not ok:
                log("the GlassToys Shell extension went away")
            return
        log("the GlassToys Shell extension is running: turning on every module")
        self.input.running = False
        self.x11 = gshell.ShellX11(self.bridge)
        self.input = gshell.ShellInputListener(self.bridge, self._from_input_thread)
        self._input_interest()
        self.x11_session = True
        for m in self.modules:
            if m.enabled and not m.running:
                self._start_module(m)
        self.sync_shortcuts()
        if self.tray:
            self.tray.refresh_menu()

    def _focus_mapped(self, win, *_):
        """On Wayland, give our new windows the focus: GNOME ignores an app activating itself."""
        try:
            if (self.x11_session and win.get_window_type() == Gtk.WindowType.TOPLEVEL and
                    win.get_accept_focus() and win.get_focus_on_map() and
                    win.get_type_hint() in (Gdk.WindowTypeHint.NORMAL, Gdk.WindowTypeHint.DIALOG) and
                    win.get_window() is not None):
                self.x11.focus_own(win.get_window())
        except Exception:
            log(traceback.format_exc())
        return True

    def quit(self, *_):
        for m in self.modules:
            if m.running:
                try:
                    m.stop()
                except Exception:
                    log(traceback.format_exc())
        if self.tray:
            self.tray.stop()
        try:
            os.unlink(client.socket_path())
        except OSError:
            pass
        self.config.save()
        Gtk.main_quit()
        return False

    def _start_module(self, m):
        try:
            m.start()
            m.running = True
        except Exception:
            log(f"{m.name} failed to start:\n{traceback.format_exc()}")

    def _stop_module(self, m):
        try:
            m.stop()
        except Exception:
            log(f"{m.name} failed to stop:\n{traceback.format_exc()}")
        m.running = False

    def set_module_enabled(self, m, on):
        if on and not m.running and (self.x11_session or not m.needs_x11):
            self._start_module(m)
        elif not on and m.running:
            self._stop_module(m)
        self.sync_shortcuts()
        if self.tray:
            self.tray.refresh_menu()

    def module_available(self, m):
        return self.x11_session or not m.needs_x11

    # ── shortcuts ─────────────────────────────────────────────────────
    def shortcut_for(self, m, action):
        return normalize(self.config.shortcut(f"{m.id}.{action.id}", action.default))

    def set_shortcut(self, m, action, accel):
        self.config.set_shortcut(f"{m.id}.{action.id}", normalize(accel) if accel else "")
        self.sync_shortcuts()

    def sync_shortcuts(self):
        wanted, defaults = {}, set()
        user_set = self.config.data["shortcuts"]
        for m in self.modules:
            if not (m.enabled and self.module_available(m)):
                continue
            for a in m.actions:
                accel = self.shortcut_for(m, a)
                if accel:
                    action_id = f"{m.id}.{a.id}"
                    wanted[action_id] = (f"{m.name}: {a.label}", accel, m.id, a.id)
                    if action_id not in user_set:
                        defaults.add(action_id)
        try:
            # A built-in default that GNOME or another app already uses would fire both; leave
            # it unbound (the Shortcuts page shows the clash) rather than double-bind it.
            # IBus clashes are the exception: the default is bound anyway, and the Shortcuts
            # page offers "Free this shortcut from IBus" (we never change IBus without that click).
            if defaults and self.shortcuts.ok:
                wanted, skipped = drop_default_clashes(wanted, defaults, self.shortcuts.system_bindings(),
                                                       allowed=ibus_bindings())
                for action_id, accel, clash in skipped:
                    if (action_id, accel) not in self._logged_clashes:
                        self._logged_clashes.add((action_id, accel))
                        log(f"not binding default shortcut {accel} for {action_id}: already used by {clash}")
            self.shortcuts.sync(wanted)
        except Exception:
            log("could not sync shortcuts:\n" + traceback.format_exc())

    def all_bindings(self):
        """[(module, action, accel)] for every module (enabled or not)."""
        return [(m, a, self.shortcut_for(m, a)) for m in self.modules for a in m.actions]

    def conflicts(self, accel, skip=None):
        """Who else uses `accel`? Returns a description or None."""
        accel = normalize(accel)
        if not accel:
            return None
        for m, a, other in self.all_bindings():
            if other == accel and f"{m.id}.{a.id}" != skip and m.enabled:
                return f"{m.name}: {a.label}"
        return self.shortcuts.system_bindings().get(accel)

    def free_from_ibus(self, accel):
        """Drop `accel` from IBus's emoji hotkeys. Only for an explicit click in Settings."""
        try:
            changed = free_from_ibus(accel)
        except Exception:
            log("could not change IBus emoji hotkeys:\n" + traceback.format_exc())
            return False
        if changed:
            log(f"removed {normalize(accel)} from IBus {', '.join(changed)} at the user's request")
        return bool(changed)

    # ── autostart ─────────────────────────────────────────────────────
    def update_autostart(self):
        if self.config.get("general", "autostart"):
            cmd = " ".join(shlex.quote(a) for a in launcher_argv()) + " daemon"
            text = ("[Desktop Entry]\nType=Application\nName=GlassToys\n"
                    "Comment=Liquid Glass utilities for your desktop\n"
                    f"Exec={cmd}\nIcon=glasstoys\nX-GNOME-Autostart-enabled=true\n"
                    "X-GNOME-Autostart-Delay=3\nNoDisplay=false\nTerminal=false\n")
            os.makedirs(os.path.dirname(AUTOSTART), exist_ok=True)
            try:
                with open(AUTOSTART) as f:
                    if f.read() == text:
                        return
            except OSError:
                pass
            with open(AUTOSTART, "w") as f:
                f.write(text)
        else:
            try:
                os.unlink(AUTOSTART)
            except OSError:
                pass

    def _on_general(self, _section, key, value):
        if key in ("theme", "accent", "transparency", "reduce_transparency"):
            self.theme.refresh()
            s = Gtk.Settings.get_default()
            if s is not None:
                s.set_property("gtk-application-prefer-dark-theme", self.theme.dark)
        elif key == "autostart":
            self.update_autostart()
        elif key == "show_tray":
            if value:
                self.start_tray()
            elif self.tray:
                self.tray.stop()
                self.tray = None

    # ── tray ──────────────────────────────────────────────────────────
    def start_tray(self):
        if self.tray:
            return
        self.tray = tray.TrayIcon("glasstoys", APP_NAME, tray.paint_glasstoys, self._tray_menu,
                                  on_activate=lambda: self.show_settings())
        self.tray.set_tooltip(APP_NAME, "Liquid Glass utilities")
        self.tray.start()

    def _tray_menu(self):
        items = [tray.MenuItem("Open GlassToys…", lambda: self.show_settings()), tray.separator()]
        for m in self.modules:
            if not (m.running and m.enabled):
                continue
            extra = m.tray_items()
            if extra:
                items.append(tray.MenuItem(m.name, children=extra))
        items += [tray.separator(),
                  tray.MenuItem("Shortcuts…", lambda: self.show_settings("shortcuts")),
                  tray.MenuItem("Quit GlassToys", self.quit)]
        return items

    # ── input fan-out ─────────────────────────────────────────────────
    def subscribe_input(self, kind, cb):
        if cb not in self.input_subs[kind]:
            self.input_subs[kind].append(cb)
        self._input_interest()

    def unsubscribe_input(self, kind, cb):
        if cb in self.input_subs[kind]:
            self.input_subs[kind].remove(cb)
        self._input_interest()

    def _input_interest(self):
        self.input.set_interest(bool(self.input_subs["key"]), bool(self.input_subs["button"]))

    def _from_input_thread(self, kind, code, pressed):
        GLib.idle_add(self._deliver_input, kind, code, pressed, priority=GLib.PRIORITY_HIGH)

    def _deliver_input(self, kind, code, pressed):
        for cb in list(self.input_subs.get(kind, [])):
            try:
                cb(code, pressed)
            except Exception:
                log(traceback.format_exc())
        return False

    # ── settings window ───────────────────────────────────────────────
    def show_settings(self, page=None):
        from .settings_window import SettingsWindow
        if self.settings_window is None:
            self.settings_window = SettingsWindow(self)
            self.settings_window.connect("destroy", lambda *_: setattr(self, "settings_window", None))
        self.settings_window.open(page)
        return True

    # ── IPC ───────────────────────────────────────────────────────────
    def _listen(self):
        path = client.socket_path()
        if os.path.exists(path):
            if client.alive():
                return False
            os.unlink(path)
        srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        srv.bind(path)
        os.chmod(path, 0o600)
        srv.listen(16)
        srv.setblocking(False)
        self._server = srv
        GLib.io_add_watch(srv.fileno(), GLib.IO_IN, self._on_conn)
        return True

    def _on_conn(self, *_):
        try:
            conn, _addr = self._server.accept()
        except OSError:
            return True
        conn.settimeout(2.0)
        try:
            buf = b""
            while not buf.endswith(b"\n"):
                chunk = conn.recv(65536)
                if not chunk:
                    break
                buf += chunk
            try:
                req = json.loads(buf.decode() or "{}")
                resp = self.handle(req)
            except Exception as e:
                log(traceback.format_exc())
                resp = {"ok": False, "error": str(e)}
            conn.sendall((json.dumps(resp, default=str) + "\n").encode())
        except OSError:
            pass
        finally:
            conn.close()
        return True

    def find_module(self, name):
        key = (name or "").replace("-", "_").lower()
        aliases = {"palette": "command_palette", "launcher": "command_palette", "cmd": "command_palette",
                   "spotlight": "command_palette", "aot": "always_on_top", "pin": "always_on_top",
                   "picker": "color_picker", "colour_picker": "color_picker", "paste": "advanced_paste",
                   "extract": "text_extractor", "text": "text_extractor", "cleaner": "file_cleaner",
                   "disk": "file_cleaner", "zoom": "zoomit", "mouse_utilities": "mouse"}
        key = aliases.get(key, key)
        return self.by_id.get(key)

    def handle(self, req):
        cmd = req.get("cmd")
        if cmd == "ping":
            return {"ok": True, "version": __version__}
        if cmd == "settings":
            self.show_settings(req.get("page"))
            return {"ok": True}
        if cmd == "quit":
            GLib.idle_add(self.quit)
            return {"ok": True}
        if cmd == "status":
            return {"ok": True, "version": __version__, "x11": self.x11_session, "backend": self.backend_name(),
                    "modules": {m.id: {"name": m.name, "enabled": m.enabled, "running": m.running,
                                       "status": m.status()} for m in self.modules}}
        if cmd == "reset-shortcuts":
            self.config.data["shortcuts"] = {}
            self.config.save_later()
            self.sync_shortcuts()
            return {"ok": True, "installed": self.shortcuts.installed()}
        if cmd == "sync-shortcuts":
            self.sync_shortcuts()
            return {"ok": True, "installed": self.shortcuts.installed()}
        if cmd == "run":
            self.startup_id = req.get("startup_id")
            m = self.find_module(req.get("module"))
            if m is None:
                return {"ok": False, "error": f"unknown module '{req.get('module')}'"}
            if not self.module_available(m):
                return {"ok": False, "error": f"{m.name} needs an X11 session or, on GNOME Wayland, "
                                             "the GlassToys Shell extension (log out and back in after installing)"}
            if not m.enabled and not req.get("force"):
                self.osd.show(f"{m.name} is turned off", "Turn it on in GlassToys settings",
                              icon=m.icon, gradient=m.gradient)
                return {"ok": False, "error": f"{m.name} is disabled (enable it in settings)"}
            if not m.running:
                self._start_module(m)
            action = req.get("action") or (m.actions[0].id if m.actions else "")
            try:
                result = m.run_action(action, req.get("args") or {})
            except Exception as e:
                log(f"{m.name}.{action} failed:\n{traceback.format_exc()}")
                self.osd.show(f"{m.name} hit a problem", str(e)[:120], icon="dialog-warning-symbolic",
                              gradient="orange")
                return {"ok": False, "error": str(e)}
            return {"ok": True, "result": result}
        return {"ok": False, "error": f"unknown command '{cmd}'"}


def run_daemon():
    if not os.environ.get("GDK_BACKEND") and session_is_x11():
        os.environ["GDK_BACKEND"] = "x11"
    Gdk.set_allowed_backends("x11,*")
    if not Gtk.init_check(sys.argv)[0]:
        print("GlassToys needs a graphical session.", file=sys.stderr)
        return 1
    if os.environ.pop("GLASSTOYS_RESET_GDK_BACKEND", None):
        os.environ.pop("GDK_BACKEND", None)     # apps launched from GlassToys pick their own backend
    GLib.set_prgname("glasstoys")
    GLib.set_application_name(APP_NAME)
    Gtk.Window.set_default_icon_name("glasstoys")
    return App().run()
