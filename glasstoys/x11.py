"""Thin ctypes layer over Xlib, XTest, XInput2 and XFixes.

Everything here uses its own X connection, separate from GDK's, so nothing fights over
Xlib's per-connection state. `X11` is used from the GTK main thread only; `InputListener`
owns a second connection on a background thread.
"""

import ctypes
import os
import select
import threading
import time
from ctypes import (POINTER, Structure, Union, byref, c_char, c_char_p, c_double, c_int, c_long,
                    c_ubyte, c_uint, c_ulong, c_void_p)

XA_ATOM, XA_CARDINAL, XA_WINDOW, XA_STRING = 4, 6, 33, 31
GENERIC_EVENT = 35
XI_RawKeyPress, XI_RawKeyRelease, XI_RawButtonPress, XI_RawButtonRelease, XI_RawMotion = 13, 14, 15, 16, 17
XI_ALL_MASTER_DEVICES = 1


def session_is_x11():
    if os.environ.get("XDG_SESSION_TYPE", "").lower() == "wayland" or os.environ.get("WAYLAND_DISPLAY"):
        return False
    return bool(os.environ.get("DISPLAY"))


class XClassHint(Structure):
    _fields_ = [("res_name", c_void_p), ("res_class", c_void_p)]


class XGenericEventCookie(Structure):
    _fields_ = [("type", c_int), ("serial", c_ulong), ("send_event", c_int), ("display", c_void_p),
                ("extension", c_int), ("evtype", c_int), ("cookie", c_uint), ("data", c_void_p)]


class XIValuatorState(Structure):
    _fields_ = [("mask_len", c_int), ("mask", POINTER(c_ubyte)), ("values", POINTER(c_double))]


class XIRawEvent(Structure):
    _fields_ = [("type", c_int), ("serial", c_ulong), ("send_event", c_int), ("display", c_void_p),
                ("extension", c_int), ("evtype", c_int), ("time", c_ulong), ("deviceid", c_int),
                ("sourceid", c_int), ("detail", c_int), ("flags", c_int),
                ("valuators", XIValuatorState), ("raw_values", POINTER(c_double))]


class XIEventMask(Structure):
    _fields_ = [("deviceid", c_int), ("mask_len", c_int), ("mask", POINTER(c_ubyte))]


class XEvent(Union):
    _fields_ = [("type", c_int), ("pad", c_long * 24)]


_libs = {}


def _lib(name):
    if name not in _libs:
        try:
            _libs[name] = ctypes.CDLL(name)
        except OSError:
            _libs[name] = None
    return _libs[name]


def _setup_xlib(X):
    vp, ul = c_void_p, c_ulong
    X.XOpenDisplay.restype, X.XOpenDisplay.argtypes = vp, [c_char_p]
    X.XCloseDisplay.argtypes = [vp]
    X.XDefaultRootWindow.restype, X.XDefaultRootWindow.argtypes = ul, [vp]
    X.XInternAtom.restype, X.XInternAtom.argtypes = ul, [vp, c_char_p, c_int]
    X.XGetWindowProperty.argtypes = [vp, ul, ul, c_long, c_long, c_int, ul, POINTER(ul), POINTER(c_int),
                                     POINTER(ul), POINTER(ul), POINTER(vp)]
    X.XChangeProperty.argtypes = [vp, ul, ul, ul, c_int, c_int, c_void_p, c_int]
    X.XDeleteProperty.argtypes = [vp, ul, ul]
    X.XGetClassHint.argtypes = [vp, ul, POINTER(XClassHint)]
    X.XFree.argtypes = [vp]
    X.XStringToKeysym.restype, X.XStringToKeysym.argtypes = ul, [c_char_p]
    X.XKeysymToKeycode.restype, X.XKeysymToKeycode.argtypes = c_ubyte, [vp, ul]
    X.XQueryKeymap.argtypes = [vp, c_char * 32]
    X.XFlush.argtypes = [vp]
    X.XSync.argtypes = [vp, c_int]
    X.XQueryPointer.argtypes = [vp, ul, POINTER(ul), POINTER(ul), POINTER(c_int), POINTER(c_int),
                                POINTER(c_int), POINTER(c_int), POINTER(c_uint)]
    X.XWarpPointer.argtypes = [vp, ul, ul, c_int, c_int, c_uint, c_uint, c_int, c_int]
    X.XQueryExtension.argtypes = [vp, c_char_p, POINTER(c_int), POINTER(c_int), POINTER(c_int)]
    X.XPending.argtypes = [vp]
    X.XNextEvent.argtypes = [vp, c_void_p]
    X.XGetEventData.argtypes = [vp, c_void_p]
    X.XFreeEventData.argtypes = [vp, c_void_p]
    X.XConnectionNumber.argtypes = [vp]
    X.XQueryTree.argtypes = [vp, ul, POINTER(ul), POINTER(ul), POINTER(c_void_p), POINTER(c_uint)]


class X11:
    TERMINALS = ("gnome-terminal", "kgx", "ptyxis", "tilix", "terminator", "kitty", "alacritty",
                 "wezterm", "konsole", "xfce4-terminal", "foot", "guake", "tilda", "terminology",
                 "lxterminal", "mate-terminal", "qterminal", "sakura", "blackbox", "xterm", "urxvt",
                 "rxvt", "st-256color", "ghostty", "contour", "termite", "tabby", "hyper", "warp")
    MODIFIERS = ("Super_L", "Super_R", "Alt_L", "Alt_R", "Shift_L", "Shift_R", "Control_L",
                 "Control_R", "Meta_L", "Meta_R", "ISO_Level3_Shift")

    def __init__(self):
        self.ok = False
        self.X = _lib("libX11.so.6")
        self.T = _lib("libXtst.so.6")
        self.F = _lib("libXfixes.so.3")
        if not self.X or not session_is_x11():
            return
        _setup_xlib(self.X)
        if self.T:
            self.T.XTestFakeKeyEvent.argtypes = [c_void_p, c_uint, c_int, c_ulong]
            self.T.XTestFakeButtonEvent.argtypes = [c_void_p, c_uint, c_int, c_ulong]
        if self.F:
            self.F.XFixesHideCursor.argtypes = [c_void_p, c_ulong]
            self.F.XFixesShowCursor.argtypes = [c_void_p, c_ulong]
        self.dpy = self.X.XOpenDisplay(None)
        if not self.dpy:
            return
        self.root = self.X.XDefaultRootWindow(self.dpy)
        self._atoms = {}
        self._cursor_hidden = False
        # swallow errors on our own connection (windows vanish all the time); pass others on
        HANDLER = ctypes.CFUNCTYPE(c_int, c_void_p, c_void_p)
        self.X.XSetErrorHandler.restype, self.X.XSetErrorHandler.argtypes = c_void_p, [HANDLER]
        self._prev = None

        def on_error(display, event):
            if display == self.dpy or not self._prev:
                return 0
            return self._prev(display, event)

        self._handler = HANDLER(on_error)
        prev = self.X.XSetErrorHandler(self._handler)
        self._prev = HANDLER(prev) if prev else None
        self.ok = True

    # ── atoms and properties ──────────────────────────────────────────
    def atom(self, name):
        if name not in self._atoms:
            self._atoms[name] = self.X.XInternAtom(self.dpy, name.encode(), False)
        return self._atoms[name]

    def get_property(self, win, name, ptype=0, length=1024):
        """Return (format, list-of-values or bytes) or (0, None)."""
        if not self.ok or not win:
            return 0, None
        ul = c_ulong
        atype, fmt, n, after, prop = ul(), c_int(), ul(), ul(), c_void_p()
        st = self.X.XGetWindowProperty(self.dpy, win, self.atom(name), 0, length, False, ptype,
                                       byref(atype), byref(fmt), byref(n), byref(after), byref(prop))
        if st != 0 or not prop.value:
            return 0, None
        try:
            if fmt.value == 32:            # Xlib hands back C longs for 32-bit data
                arr = ctypes.cast(prop, POINTER(c_ulong))
                return 32, [arr[i] for i in range(n.value)]
            if fmt.value == 8:
                return 8, ctypes.string_at(prop, n.value)
            arr = ctypes.cast(prop, POINTER(ctypes.c_ushort))
            return fmt.value, [arr[i] for i in range(n.value)]
        finally:
            self.X.XFree(prop)

    def set_cardinal(self, win, name, values):
        if not self.ok:
            return
        arr = (c_ulong * len(values))(*values)
        self.X.XChangeProperty(self.dpy, win, self.atom(name), XA_CARDINAL, 32, 0, arr, len(values))
        self.X.XFlush(self.dpy)

    def delete_property(self, win, name):
        if self.ok:
            self.X.XDeleteProperty(self.dpy, win, self.atom(name))
            self.X.XFlush(self.dpy)

    def active_window(self):
        _, v = self.get_property(self.root, "_NET_ACTIVE_WINDOW", XA_WINDOW, 1)
        return v[0] if v else 0

    def window_class(self, win):
        """(res_name, res_class) lower-cased, e.g. ('gnome-terminal-server', 'gnome-terminal-server')."""
        if not self.ok or not win:
            return "", ""
        hint = XClassHint()
        if not self.X.XGetClassHint(self.dpy, win, byref(hint)):
            return "", ""
        out = []
        for p in (hint.res_name, hint.res_class):
            if p:
                out.append(ctypes.string_at(p).decode(errors="replace").lower())
                self.X.XFree(p)
            else:
                out.append("")
        return tuple(out)

    def window_pid(self, win):
        _, v = self.get_property(win, "_NET_WM_PID", XA_CARDINAL, 1)
        return int(v[0]) if v else 0

    def frame_extents(self, win):
        """Client-side shadow margins (_GTK_FRAME_EXTENTS) as (left, right, top, bottom)."""
        _, v = self.get_property(win, "_GTK_FRAME_EXTENTS", XA_CARDINAL, 4)
        return tuple(int(x) for x in v) if v and len(v) == 4 else (0, 0, 0, 0)

    def set_opacity(self, win, frac):
        frac = max(0.05, min(1.0, frac))
        if frac >= 0.999:
            self.delete_property(win, "_NET_WM_WINDOW_OPACITY")
        else:
            self.set_cardinal(win, "_NET_WM_WINDOW_OPACITY", [int(frac * 0xFFFFFFFF)])

    def get_opacity(self, win):
        _, v = self.get_property(win, "_NET_WM_WINDOW_OPACITY", XA_CARDINAL, 1)
        return (v[0] / 0xFFFFFFFF) if v else 1.0

    # ── pointer ───────────────────────────────────────────────────────
    def pointer(self):
        if not self.ok:
            return 0, 0, 0
        r, c = c_ulong(), c_ulong()
        rx, ry, wx, wy, mask = c_int(), c_int(), c_int(), c_int(), c_uint()
        self.X.XQueryPointer(self.dpy, self.root, byref(r), byref(c), byref(rx), byref(ry),
                             byref(wx), byref(wy), byref(mask))
        return rx.value, ry.value, mask.value

    def warp(self, x, y):
        if self.ok:
            self.X.XWarpPointer(self.dpy, 0, self.root, 0, 0, 0, 0, int(x), int(y))
            self.X.XFlush(self.dpy)

    def hide_cursor(self, hide=True):
        if not (self.ok and self.F) or hide == self._cursor_hidden:
            return
        (self.F.XFixesHideCursor if hide else self.F.XFixesShowCursor)(self.dpy, self.root)
        self.X.XFlush(self.dpy)
        self._cursor_hidden = hide

    # ── keyboard ──────────────────────────────────────────────────────
    def keycode(self, name):
        return self.X.XKeysymToKeycode(self.dpy, self.X.XStringToKeysym(name.encode())) if self.ok else 0

    def keys_down(self):
        km = (c_char * 32)()
        self.X.XQueryKeymap(self.dpy, km)
        bits = km.raw
        return {i for i in range(256) if (bits[i // 8] >> (i % 8)) & 1}

    def modifiers_down(self):
        if not self.ok:
            return []
        down = self.keys_down()
        return [kc for kc in (self.keycode(m) for m in self.MODIFIERS) if kc and kc in down]

    def release_modifiers(self):
        for kc in self.modifiers_down():
            self.T.XTestFakeKeyEvent(self.dpy, kc, False, 0)
        self.X.XFlush(self.dpy)

    def send_combo(self, *names):
        """Press and release a key combination, e.g. send_combo('Control_L', 'v')."""
        if not (self.ok and self.T):
            return False
        self.release_modifiers()
        kcs = [self.keycode(n) for n in names]
        for kc in kcs:
            self.T.XTestFakeKeyEvent(self.dpy, kc, True, 0)
        for kc in reversed(kcs):
            self.T.XTestFakeKeyEvent(self.dpy, kc, False, 0)
        self.X.XFlush(self.dpy)
        return True

    def is_terminal(self, win=None):
        name, cls = self.window_class(win or self.active_window())
        both = f"{name}.{cls}"
        return any(t in both for t in self.TERMINALS)

    def paste(self, win=None):
        """Send Ctrl+V (Ctrl+Shift+V in terminals) to the focused window."""
        if self.is_terminal(win):
            return self.send_combo("Control_L", "Shift_L", "v")
        return self.send_combo("Control_L", "v")

    def copy(self, win=None):
        if self.is_terminal(win):
            return self.send_combo("Control_L", "Shift_L", "c")
        return self.send_combo("Control_L", "c")

    def click(self, button=1):
        if self.ok and self.T:
            self.T.XTestFakeButtonEvent(self.dpy, button, True, 0)
            self.T.XTestFakeButtonEvent(self.dpy, button, False, 0)
            self.X.XFlush(self.dpy)


class InputListener(threading.Thread):
    """Watches raw key and button events through XInput2 on its own connection.

    Only key *codes* are forwarded (no text, nothing stored); modules use them to spot
    double-Ctrl presses or "any key" activity. Key events are only selected while some
    module asks for them.
    """

    def __init__(self, dispatch):
        super().__init__(daemon=True, name="glasstoys-xinput")
        self.dispatch = dispatch     # dispatch(kind, code, pressed) from this thread
        self.want_keys = False
        self.want_buttons = False
        self._applied = None
        self.running = True
        self.ready = threading.Event()

    def set_interest(self, keys, buttons):
        self.want_keys, self.want_buttons = bool(keys), bool(buttons)

    def run(self):
        X, Xi = _lib("libX11.so.6"), _lib("libXi.so.6")
        if not X or not Xi or not session_is_x11():
            self.ready.set()
            return
        _setup_xlib(X)
        Xi.XIQueryVersion.argtypes = [c_void_p, POINTER(c_int), POINTER(c_int)]
        Xi.XISelectEvents.argtypes = [c_void_p, c_ulong, POINTER(XIEventMask), c_int]
        dpy = X.XOpenDisplay(None)
        if not dpy:
            self.ready.set()
            return
        root = X.XDefaultRootWindow(dpy)
        opcode, evb, errb = c_int(), c_int(), c_int()
        if not X.XQueryExtension(dpy, b"XInputExtension", byref(opcode), byref(evb), byref(errb)):
            self.ready.set()
            return
        major, minor = c_int(2), c_int(2)
        Xi.XIQueryVersion(dpy, byref(major), byref(minor))
        fd = X.XConnectionNumber(dpy)
        ev = XEvent()
        cookie_p = ctypes.cast(ctypes.pointer(ev), POINTER(XGenericEventCookie))
        self.ready.set()
        while self.running:
            want = (self.want_keys, self.want_buttons)
            if want != self._applied:
                buf = (c_ubyte * 4)()
                types = ([XI_RawKeyPress, XI_RawKeyRelease] if want[0] else []) + \
                        ([XI_RawButtonPress, XI_RawButtonRelease] if want[1] else [])
                for t in types:
                    buf[t >> 3] |= 1 << (t & 7)
                mask = XIEventMask(XI_ALL_MASTER_DEVICES, 4, ctypes.cast(buf, POINTER(c_ubyte)))
                Xi.XISelectEvents(dpy, root, byref(mask), 1)
                X.XFlush(dpy)
                self._applied = want
            while X.XPending(dpy):
                X.XNextEvent(dpy, byref(ev))
                cookie = cookie_p.contents
                if cookie.type != GENERIC_EVENT or cookie.extension != opcode.value:
                    continue
                if not X.XGetEventData(dpy, cookie_p):
                    continue
                try:
                    raw = ctypes.cast(cookie.data, POINTER(XIRawEvent)).contents
                    t, code = cookie.evtype, raw.detail
                finally:
                    X.XFreeEventData(dpy, cookie_p)
                if t in (XI_RawKeyPress, XI_RawKeyRelease):
                    self.dispatch("key", code, t == XI_RawKeyPress)
                elif t in (XI_RawButtonPress, XI_RawButtonRelease):
                    self.dispatch("button", code, t == XI_RawButtonPress)
            try:
                select.select([fd], [], [], 0.3)
            except (OSError, ValueError):
                time.sleep(0.3)
