"""Awake: keep the computer awake indefinitely, for a while, or until a set time."""

import datetime
import os
import shutil
import signal
import subprocess
import time

from gi.repository import Gio, GLib

from .. import tray, util
from .base import Action, Choice, DateTime, Group, Info, Module, Number, Switch, Text

INHIBIT_SUSPEND, INHIBIT_IDLE = 4, 8


def parse_when(text, now=None):
    """'21:30', '2026-12-01 09:00', '2026-12-01T09:00' -> datetime (today/tomorrow for a bare time)."""
    now = now or datetime.datetime.now()
    text = (text or "").strip().replace("T", " ")
    for fmt in ("%Y-%m-%d %H:%M", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d"):
        try:
            return datetime.datetime.strptime(text, fmt)
        except ValueError:
            pass
    for fmt in ("%H:%M", "%H:%M:%S", "%I:%M %p", "%I %p", "%I:%M%p", "%I%p"):
        try:
            t = datetime.datetime.strptime(text.upper(), fmt).time()
        except ValueError:
            continue
        when = datetime.datetime.combine(now.date(), t)
        return when if when > now else when + datetime.timedelta(days=1)
    return None


def battery_percent():
    base = "/sys/class/power_supply"
    try:
        for d in os.listdir(base):
            if d.startswith("BAT"):
                with open(os.path.join(base, d, "capacity")) as f:
                    cap = int(f.read().strip())
                with open(os.path.join(base, d, "status")) as f:
                    status = f.read().strip()
                return cap, status
    except (OSError, ValueError):
        pass
    return None, None


class Inhibitor:
    """Holds a GNOME SessionManager inhibit; falls back to systemd-inhibit."""

    def __init__(self):
        self.cookie = None
        self.proc = None
        self.flags = 0
        self.proxy = None
        try:
            self.proxy = Gio.DBusProxy.new_for_bus_sync(
                Gio.BusType.SESSION, Gio.DBusProxyFlags.DO_NOT_AUTO_START, None, "org.gnome.SessionManager",
                "/org/gnome/SessionManager", "org.gnome.SessionManager", None)
            if self.proxy.get_name_owner() is None:
                self.proxy = None
        except GLib.Error:
            self.proxy = None

    def hold(self, flags, reason):
        if flags == self.flags and (self.cookie or self.proc):
            return True
        self.release()
        if self.proxy is not None:
            try:
                self.cookie = self.proxy.call_sync("Inhibit", GLib.Variant("(susu)", ("glasstoys", 0, reason, flags)),
                                                   Gio.DBusCallFlags.NONE, 3000, None).unpack()[0]
                self.flags = flags
                return True
            except GLib.Error as e:
                print("awake: SessionManager.Inhibit failed:", e.message, flush=True)
        if shutil.which("systemd-inhibit"):
            what = "sleep:idle" if flags & INHIBIT_IDLE else "sleep"
            self.proc = subprocess.Popen(["systemd-inhibit", f"--what={what}", "--who=GlassToys", f"--why={reason}",
                                          "--mode=block", "sleep", "infinity"], start_new_session=True,
                                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            self.flags = flags
            return True
        return False

    def release(self):
        if self.cookie is not None and self.proxy is not None:
            try:
                self.proxy.call_sync("Uninhibit", GLib.Variant("(u)", (self.cookie,)), Gio.DBusCallFlags.NONE, 3000, None)
            except GLib.Error:
                pass
        self.cookie = None
        if self.proc is not None:
            try:
                os.killpg(self.proc.pid, signal.SIGTERM)
            except OSError:
                pass
            self.proc = None
        self.flags = 0

    @property
    def active(self):
        return self.cookie is not None or self.proc is not None


class Awake(Module):
    id = "awake"
    name = "Awake"
    icon = "display-brightness-symbolic"
    gradient = "orange"
    summary = "Keep the computer awake for as long as you need, without touching power settings."
    description = ("Stop the computer from sleeping (and optionally the screen from turning off) indefinitely, "
                   "for a set time, or until a time you choose. Your power settings are never changed; "
                   "everything is released when Awake stops.")
    needs_x11 = False         # only talks to the session manager
    actions = [Action("toggle", "Toggle Awake", "<Control><Super>a", "Switch between off and your last mode"),
               Action("indefinite", "Keep awake indefinitely", "", launcher=True),
               Action("timed", "Keep awake for the set time", "", launcher=True),
               Action("off", "Turn Awake off", "", launcher=True)]

    def __init__(self, app):
        super().__init__(app)
        self.inhibitor = None
        self.expires = None        # monotonic deadline for timed / until
        self.watch_pid = None
        self.tick_source = 0
        self.icon_item = None
        self.started_at = None

    def schema(self):
        return [
            Group("Mode", [
                Choice("mode", "Behaviour", "off", style="segmented",
                       options=[("off", "Off"), ("indefinite", "Indefinitely"), ("timed", "For a while"),
                                ("until", "Until")]),
                Number("hours", "Hours", 1, min=0, max=999, when={"mode": "timed"}),
                Number("minutes", "Minutes", 0, min=0, max=59, when={"mode": "timed"}),
                DateTime("until", "Until", "", "A time like 18:30 (today, or tomorrow if it has passed) "
                         "or a date and time like 2026-12-24 09:00.", when={"mode": "until"}),
                Switch("keep_screen_on", "Keep the screen on", False,
                       "Also stop the screen from dimming, blanking and locking while Awake is active."),
            ]),
            Group("Smart stop", [
                Number("battery_floor", "Stop when battery falls below", 0, "0 turns this off.", min=0,
                       max=95, step=5, unit="%"),
                Switch("stop_on_battery", "Only while plugged in", False,
                       "Pause when the computer runs on battery; resume when it's plugged in again."),
            ]),
            Group("Top bar", [
                Choice("tray", "Show Awake's cup icon", "active",
                       options=[("active", "While Awake is on"), ("always", "Always"), ("never", "Never")]),
                Text("tray_times", "Quick durations", "15, 30, 60, 120, 240",
                     "Minutes offered in the cup icon's menu, separated by commas.", width=24),
            ]),
            Group("Command line", [Info("glasstoys awake --time-limit 3600 · glasstoys awake --expire-at 18:00 · "
                                        "glasstoys awake --display-on true --pid 1234 · glasstoys awake off")]),
        ]

    def extra_defaults(self):
        return {"last_mode": "indefinite", "expires_at": 0}

    # ── lifecycle ──
    def start(self):
        self.inhibitor = Inhibitor()
        mode = self.s("mode")
        if mode == "timed" and self.s("expires_at"):
            left = self.s("expires_at") - time.time()
            if left > 0:                   # resume a timer that was running before a restart
                self.apply(resume_left=left)
                return
            self.set("mode", "off")
        self.apply()

    def stop(self):
        if self.inhibitor:
            self.inhibitor.release()
        self._stop_tick()
        self._update_tray(force_hide=True)

    def on_setting(self, key, value):
        if key in ("mode", "hours", "minutes", "until", "keep_screen_on", "stop_on_battery"):
            self.apply()
        elif key in ("tray", "tray_times"):
            self._update_tray()

    # ── core ──
    def apply(self, resume_left=None):
        mode = self.s("mode")
        self.expires = None
        if mode == "timed":
            secs = resume_left if resume_left is not None else int(self.s("hours")) * 3600 + int(self.s("minutes")) * 60
            if secs <= 0:
                mode = "off"
            else:
                self.expires = time.monotonic() + secs
                if resume_left is None:
                    self.config.set(self.id, "expires_at", time.time() + secs, notify=False)
        elif mode == "until":
            when = parse_when(self.s("until"))
            if when is None or when <= datetime.datetime.now():
                mode = "off"
            else:
                self.expires = time.monotonic() + (when - datetime.datetime.now()).total_seconds()
        if mode != "off":
            self.config.set(self.id, "last_mode", mode, notify=False)
            flags = INHIBIT_SUSPEND | (INHIBIT_IDLE if self.s("keep_screen_on") else 0)
            paused = self.s("stop_on_battery") and battery_percent()[1] == "Discharging"
            if paused:
                self.inhibitor.release()
            else:
                self.inhibitor.hold(flags, self._reason(mode))
            if self.started_at is None:
                self.started_at = time.monotonic()
            self._start_tick()
        else:
            self.inhibitor.release()
            self.started_at = None
            self.watch_pid = None
            self._stop_tick()
        self._update_tray()

    def _reason(self, mode):
        return {"indefinite": "Keeping awake indefinitely", "timed": "Keeping awake for a while",
                "until": "Keeping awake until a set time"}.get(mode, "Keeping awake")

    def _start_tick(self):
        if not self.tick_source:
            self.tick_source = GLib.timeout_add_seconds(1, self._tick)

    def _stop_tick(self):
        if self.tick_source:
            GLib.source_remove(self.tick_source)
            self.tick_source = 0

    def _tick(self):
        if self.expires is not None and time.monotonic() >= self.expires:
            self._end("Time's up: your computer can sleep again")
            return False
        if self.watch_pid and not os.path.exists(f"/proc/{self.watch_pid}"):
            self._end(f"Process {self.watch_pid} finished")
            return False
        cap, status = battery_percent()
        floor = int(self.s("battery_floor") or 0)
        if cap is not None and floor and status == "Discharging" and cap < floor:
            self._end(f"Battery below {floor}%")
            return False
        if self.s("stop_on_battery") and status is not None:
            on_battery = status == "Discharging"
            if on_battery and self.inhibitor.active:
                self.inhibitor.release()
            elif not on_battery and not self.inhibitor.active:
                self.inhibitor.hold(INHIBIT_SUSPEND | (INHIBIT_IDLE if self.s("keep_screen_on") else 0),
                                    self._reason(self.s("mode")))
        if self.icon_item is not None:
            self.icon_item.set_tooltip("Awake", self.status() or "")
        return True

    def _end(self, why):
        self.tick_source = 0
        self.set("mode", "off")
        self.osd("Awake ended", why)

    def remaining(self):
        return None if self.expires is None else max(0, self.expires - time.monotonic())

    def status(self):
        mode = self.s("mode") if self.running else "off"
        if mode == "off":
            return None
        screen = " · screen on" if self.s("keep_screen_on") else ""
        if not self.inhibitor.active:
            return "Paused on battery"
        if mode == "indefinite":
            return "Awake indefinitely" + screen
        left = self.remaining()
        return f"Awake · {util.fmt_duration(left, short=True)} left{screen}" if left is not None else "Awake" + screen

    # ── tray ──
    def _tray_times(self):
        out = []
        for part in str(self.s("tray_times") or "").replace(";", ",").split(","):
            try:
                v = int(part.strip())
                if v > 0:
                    out.append(v)
            except ValueError:
                pass
        return out or [30, 60, 120]

    def _menu(self):
        mode = self.s("mode")
        items = [tray.MenuItem("Off", lambda: self.set("mode", "off"), checked=mode == "off", radio=True),
                 tray.MenuItem("Keep awake indefinitely", lambda: self.set("mode", "indefinite"),
                               checked=mode == "indefinite", radio=True)]
        temp = [tray.MenuItem(self._dur_label(m), lambda m=m: self.keep_for(m * 60)) for m in self._tray_times()]
        items.append(tray.MenuItem("Keep awake temporarily", children=temp, checked=None))
        items += [tray.separator(),
                  tray.MenuItem("Keep screen on", lambda: self.set("keep_screen_on", not self.s("keep_screen_on")),
                                checked=bool(self.s("keep_screen_on"))),
                  tray.separator(),
                  tray.MenuItem("Awake settings…", lambda: self.app.show_settings(self.id))]
        return items

    @staticmethod
    def _dur_label(minutes):
        if minutes % 60 == 0:
            h = minutes // 60
            return f"{h} hour{'s' if h != 1 else ''}"
        return f"{minutes} minutes"

    def tray_items(self):
        return self._menu()

    def _update_tray(self, force_hide=False):
        pref = self.s("tray")
        active = self.s("mode") != "off"
        want = not force_hide and (pref == "always" or (pref == "active" and active))
        if want and self.icon_item is None:
            self.icon_item = tray.TrayIcon("glasstoys-awake", "Awake", self._painter(), self._menu)
            self.icon_item.start()
        elif not want and self.icon_item is not None:
            self.icon_item.stop()
            self.icon_item = None
        if self.icon_item is not None:
            self.icon_item.set_icon(self._painter())
            self.icon_item.set_tooltip("Awake", self.status() or "Off")
            self.icon_item.refresh_menu()

    def _painter(self):
        mode = self.s("mode")
        return lambda cr: tray.paint_cup(cr, active=mode != "off", timed=mode in ("timed", "until"))

    # ── actions ──
    def keep_for(self, seconds):
        h, rem = divmod(int(seconds), 3600)
        self.config.set(self.id, "hours", h, notify=False)
        self.config.set(self.id, "minutes", rem // 60, notify=False)
        if self.s("mode") == "timed":
            self.apply()
        else:
            self.set("mode", "timed")
        self.osd("Awake", f"Staying awake for {util.fmt_duration(seconds, short=True)}")

    def do_toggle(self, **_):
        if self.s("mode") == "off":
            self.set("mode", self.s("last_mode") or "indefinite")
            self.osd("Awake is on", self.status() or "")
        else:
            self.set("mode", "off")
            self.osd("Awake is off", "Your computer can sleep normally", icon="weather-clear-night-symbolic",
                     gradient="indigo")
        return self.s("mode")

    def do_indefinite(self, **_):
        self.set("mode", "indefinite")
        self.osd("Awake is on", "Staying awake until you turn it off")

    def do_timed(self, **_):
        if self.s("mode") == "timed":
            self.apply()
        else:
            self.set("mode", "timed")
        self.osd("Awake is on", self.status() or "")

    def do_off(self, **_):
        self.set("mode", "off")
        self.osd("Awake is off", "Your computer can sleep normally", icon="weather-clear-night-symbolic",
                 gradient="indigo")

    def do_cli(self, mode="on", time_limit=None, expire_at=None, display_on=None, pid=None, **_):
        if mode == "status":
            return self.status() or "Awake is off"
        if mode == "off":
            self.set("mode", "off")
            return "Awake is off"
        if display_on is not None:
            self.config.set(self.id, "keep_screen_on", bool(display_on), notify=False)
        if time_limit:
            self.keep_for(int(time_limit))
        elif expire_at:
            when = parse_when(expire_at)
            if when is None:
                raise ValueError(f"can't understand the time '{expire_at}'")
            self.config.set(self.id, "until", when.strftime("%Y-%m-%d %H:%M"), notify=False)
            if self.s("mode") == "until":
                self.apply()
            else:
                self.set("mode", "until")
        else:
            if self.s("mode") == "indefinite":
                self.apply()
            else:
                self.set("mode", "indefinite")
        self.watch_pid = pid
        return self.status()

    def launcher_items(self):
        return [(f"Keep awake for {self._dur_label(m)}", "Awake", self.icon, lambda m=m: self.keep_for(m * 60))
                for m in self._tray_times()]
