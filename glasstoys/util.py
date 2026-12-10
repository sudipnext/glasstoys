"""Small shared helpers: background work, clipboard, sounds, time formatting."""

import os
import shutil
import subprocess
import threading
import traceback

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, Gio, GLib, Gtk


def run_async(fn, done=None, *args, **kwargs):
    """Run fn(*args) on a thread; call done(result, error) back on the main loop."""
    def work():
        try:
            res, err = fn(*args, **kwargs), None
        except Exception as e:      # handed to the callback, never lost
            res, err = None, e
            if not isinstance(e, (OSError, ValueError, RuntimeError)) and e.__class__.__name__ != "OcrError":
                traceback.print_exc()
        if done is not None:
            GLib.idle_add(lambda: (done(res, err), False)[1])
    t = threading.Thread(target=work, daemon=True)
    t.start()
    return t


class IdleSteps:
    """Run `steps` on the main loop once it has nothing else to do, `delay_ms` from now, one per
    low-priority idle callback so a shortcut pressed meanwhile is never kept waiting for long.
    Used to build popups ahead of their first use. `cancel()` drops whatever hasn't run."""

    def __init__(self, steps, delay_ms=1000):
        self.steps = list(steps)
        self.src = GLib.timeout_add(delay_ms, self._start)

    def _start(self):
        self.src = GLib.idle_add(self._step, priority=GLib.PRIORITY_LOW)
        return False

    def _step(self):
        if self.steps:
            try:
                self.steps.pop(0)()
            except Exception:
                traceback.print_exc()
        if not self.steps:
            self.src = 0
            return False
        return True

    def cancel(self):
        self.steps = []
        if self.src:
            GLib.source_remove(self.src)
            self.src = 0


def clipboard(primary=False):
    return Gtk.Clipboard.get(Gdk.SELECTION_PRIMARY if primary else Gdk.SELECTION_CLIPBOARD)


def set_clipboard_text(text):
    cb = clipboard()
    cb.set_text(text, -1)
    cb.store()


def set_clipboard_image(pixbuf):
    cb = clipboard()
    cb.set_image(pixbuf)
    cb.store()


def set_clipboard_files(paths, cut=False):
    """Put files on the clipboard the way Nautilus does, so they can be pasted into a folder."""
    uris = [GLib.filename_to_uri(os.path.abspath(p), None) for p in paths]
    gnome = ("cut" if cut else "copy") + "\n" + "\n".join(uris)
    uri_list = "\r\n".join(uris) + "\r\n"
    # Gtk.Clipboard.set_with_data isn't introspectable, so a hidden widget owns the selection
    _FileClipboard.own(gnome, uri_list, "\n".join(os.path.abspath(p) for p in paths))


class _FileClipboard:
    """Owns CLIPBOARD with gnome-copied-files / uri-list / text targets."""
    widget = None
    payload = None

    @classmethod
    def own(cls, gnome, uri_list, text):
        if cls.widget is None:
            cls.widget = Gtk.Invisible()
            cls.widget.connect("selection-get", cls._get)
            cls.widget.connect("selection-clear-event", lambda *_: setattr(cls, "payload", None) or False)
        cls.payload = (gnome, uri_list, text)
        sel = Gdk.SELECTION_CLIPBOARD
        Gtk.selection_clear_targets(cls.widget, sel)
        for i, t in enumerate(("x-special/gnome-copied-files", "text/uri-list", "UTF8_STRING", "text/plain",
                               "STRING", "TEXT")):
            Gtk.selection_add_target(cls.widget, sel, Gdk.Atom.intern(t, False), i)
        Gtk.selection_owner_set(cls.widget, sel, Gdk.CURRENT_TIME)

    @classmethod
    def _get(cls, _w, data, info, _time):
        if not cls.payload:
            return
        gnome, uri_list, text = cls.payload
        if info == 0:
            data.set(data.get_target(), 8, gnome.encode())
        elif info == 1:
            data.set(data.get_target(), 8, uri_list.encode())
        else:
            data.set_text(text, -1)


def play_sound(name):
    """Play a freedesktop sound by name ('complete', 'bell', 'alarm-clock-elapsed' ...)."""
    path = f"/usr/share/sounds/freedesktop/stereo/{name}.oga"
    if os.path.exists(path) and shutil.which("paplay"):
        subprocess.Popen(["paplay", path], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    elif shutil.which("canberra-gtk-play"):
        subprocess.Popen(["canberra-gtk-play", "-i", name], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def play_file(path):
    if path and os.path.exists(path):
        for player in (["paplay"], ["pw-play"], ["ffplay", "-nodisp", "-autoexit", "-loglevel", "quiet"]):
            if shutil.which(player[0]):
                subprocess.Popen(player + [path], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                return


def fmt_duration(seconds, short=False):
    seconds = max(0, int(seconds))
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    if short:
        if h:
            return f"{h}h {m:02d}m"
        if m:
            return f"{m}m {s:02d}s" if m < 10 else f"{m}m"
        return f"{s}s"
    if h:
        return f"{h}:{m:02d}:{s:02d}"
    return f"{m:02d}:{s:02d}"


def open_uri(uri):
    try:
        Gtk.show_uri_on_window(None, uri, Gdk.CURRENT_TIME)
    except GLib.Error:
        subprocess.Popen(["xdg-open", uri], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def open_path(path):
    open_uri(GLib.filename_to_uri(os.path.abspath(path), None))


def reveal_path(path):
    """Show a file selected in the file manager."""
    from gi.repository import Gio
    try:
        bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        bus.call_sync("org.freedesktop.FileManager1", "/org/freedesktop/FileManager1",
                      "org.freedesktop.FileManager1", "ShowItems",
                      GLib.Variant("(ass)", ([GLib.filename_to_uri(os.path.abspath(path), None)], "")),
                      None, Gio.DBusCallFlags.NONE, 2000, None)
    except GLib.Error:
        open_path(os.path.dirname(path))


def launch_app(info, files=None, ctx=None):
    """Start a desktop app without handing it GlassToys' log as its stdout/stderr (otherwise a
    chatty app, Firefox for one, fills the log for as long as it runs)."""
    uris = [f.get_uri() if hasattr(f, "get_uri") else f for f in (files or [])]
    devnull = os.open(os.devnull, os.O_RDWR)
    try:
        info.launch_uris_as_manager_with_fds(uris, ctx, GLib.SpawnFlags.SEARCH_PATH, None, None, None, None,
                                             -1, devnull, devnull)
    except (AttributeError, TypeError):
        info.launch(files or [], ctx)
    finally:
        os.close(devnull)
