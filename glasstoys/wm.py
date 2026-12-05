"""Window-manager helpers on top of libwnck (window lists, geometry, app identity)."""

import os

import gi

gi.require_version("Wnck", "3.0")
gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gio, GLib, Wnck

from . import gshell

Wnck.set_client_type(Wnck.ClientType.PAGER)     # our move/resize requests count as user actions

NORMAL_TYPES = (Wnck.WindowType.NORMAL, Wnck.WindowType.DIALOG, Wnck.WindowType.UTILITY)


def screen():
    if gshell.active():             # GNOME Wayland: the Shell Bridge sees every window, not just X11 ones
        return gshell.screen()
    s = Wnck.Screen.get_default()
    s.force_update()
    return s


def own_pid_windows():
    return os.getpid()


def is_app_window(w, include_minimized=False, all_workspaces=False):
    if w.get_window_type() not in NORMAL_TYPES or w.is_skip_tasklist():
        return False
    if not include_minimized and w.is_minimized():
        return False
    if not all_workspaces:
        ws = screen().get_active_workspace()
        if ws is not None and not w.is_pinned() and w.get_workspace() is not None and w.get_workspace() != ws:
            return False
    return w.get_pid() != os.getpid()


def app_windows(include_minimized=False, all_workspaces=False):
    """Application windows, topmost first."""
    return [w for w in reversed(screen().get_windows_stacked() or [])
            if is_app_window(w, include_minimized, all_workspaces)]


def visible_rect(win, x11):
    """Window rectangle without client-side shadows: (x, y, w, h)."""
    x, y, w, h = win.get_geometry()
    l, r, t, b = x11.frame_extents(win.get_xid()) if x11 else (0, 0, 0, 0)
    return x + l, y + t, max(1, w - l - r), max(1, h - t - b)


def window_at(px, py, x11):
    for w in app_windows():
        x, y, ww, hh = visible_rect(w, x11)
        if x <= px < x + ww and y <= py < y + hh:
            return w
    return None


def window_by_xid(xid):
    for w in screen().get_windows() or []:
        if w.get_xid() == xid:
            return w
    return None


def active_window():
    return screen().get_active_window()


def proc_cmdline(pid):
    try:
        with open(f"/proc/{pid}/cmdline", "rb") as f:
            return [a.decode(errors="replace") for a in f.read().split(b"\0") if a]
    except OSError:
        return []


def proc_cwd(pid):
    try:
        return os.readlink(f"/proc/{pid}/cwd")
    except OSError:
        return None


def proc_exe(pid):
    try:
        return os.readlink(f"/proc/{pid}/exe")
    except OSError:
        return None


_desktop_index = None


def _index_desktop_files():
    global _desktop_index
    idx = {}
    for info in Gio.AppInfo.get_all():
        if not isinstance(info, Gio.DesktopAppInfo):
            continue
        did = (info.get_id() or "").removesuffix(".desktop")
        keys = {did.lower(), did.lower().rsplit(".", 1)[-1]}
        wm = info.get_startup_wm_class()
        if wm:
            keys.add(wm.lower())
        exe = (info.get_executable() or "").rsplit("/", 1)[-1].lower()
        if exe:
            keys.add(exe)
        for k in keys:
            if k:
                idx.setdefault(k, info)
    _desktop_index = idx
    return idx


def desktop_app_for(win, x11=None):
    """Best-guess Gio.DesktopAppInfo for a window (WM_CLASS, then executable name)."""
    idx = _desktop_index or _index_desktop_files()
    app_id = win.get_app_id() if hasattr(win, "get_app_id") else ""
    if app_id:                      # GNOME already knows which app owns the window
        info = Gio.DesktopAppInfo.new(app_id)
        if info is not None:
            return info
    candidates = []
    inst, grp = (win.get_class_instance_name() or "").lower(), (win.get_class_group_name() or "").lower()
    candidates += [grp, inst]
    if grp.startswith("crx_"):
        candidates.insert(0, grp)
    pid = win.get_pid()
    exe = proc_exe(pid) if pid else None
    if exe:
        candidates.append(os.path.basename(exe).lower())
    cmd = proc_cmdline(pid) if pid else []
    if cmd:
        candidates.append(os.path.basename(cmd[0]).lower())
    for c in candidates:
        if c and c in idx:
            return idx[c]
    # snap apps: WM_CLASS like "firefox_firefox"
    for c in candidates:
        if c and "_" in c and c.split("_")[0] in idx:
            return idx[c.split("_")[0]]
    return None


def refresh_desktop_index():
    global _desktop_index
    _desktop_index = None


def move_resize(win, x, y, w, h, x11=None):
    """Place a window so its *visible* rect is (x, y, w, h), compensating for CSD shadows."""
    if win.is_maximized():
        win.unmaximize()
    if win.is_fullscreen():
        win.set_fullscreen(False)
    l, r, t, b = x11.frame_extents(win.get_xid()) if x11 else (0, 0, 0, 0)
    mask = (Wnck.WindowMoveResizeMask.X | Wnck.WindowMoveResizeMask.Y |
            Wnck.WindowMoveResizeMask.WIDTH | Wnck.WindowMoveResizeMask.HEIGHT)
    win.set_geometry(Wnck.WindowGravity.STATIC if False else Wnck.WindowGravity.CURRENT, mask,
                     int(x - l), int(y - t), int(w + l + r), int(h + t + b))


def activate(win):
    win.activate(GLib.get_monotonic_time() // 1000 & 0xFFFFFFFF)
