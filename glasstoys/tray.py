"""System tray icon via the StatusNotifierItem + dbusmenu protocols, written against Gio.

No AppIndicator library is needed: GNOME's AppIndicator extension (enabled on Ubuntu)
reads these D-Bus interfaces directly.
"""

import itertools
import os

import cairo
from gi.repository import Gio, GLib

SNI_XML = """<node><interface name="org.kde.StatusNotifierItem">
<property name="Category" type="s" access="read"/><property name="Id" type="s" access="read"/>
<property name="Title" type="s" access="read"/><property name="Status" type="s" access="read"/>
<property name="WindowId" type="i" access="read"/><property name="IconName" type="s" access="read"/>
<property name="IconThemePath" type="s" access="read"/><property name="IconPixmap" type="a(iiay)" access="read"/>
<property name="OverlayIconName" type="s" access="read"/><property name="AttentionIconName" type="s" access="read"/>
<property name="AttentionIconPixmap" type="a(iiay)" access="read"/>
<property name="ToolTip" type="(sa(iiay)ss)" access="read"/><property name="ItemIsMenu" type="b" access="read"/>
<property name="Menu" type="o" access="read"/>
<method name="ContextMenu"><arg name="x" type="i" direction="in"/><arg name="y" type="i" direction="in"/></method>
<method name="Activate"><arg name="x" type="i" direction="in"/><arg name="y" type="i" direction="in"/></method>
<method name="SecondaryActivate"><arg name="x" type="i" direction="in"/><arg name="y" type="i" direction="in"/></method>
<method name="Scroll"><arg name="delta" type="i" direction="in"/><arg name="orientation" type="s" direction="in"/></method>
<signal name="NewTitle"/><signal name="NewIcon"/><signal name="NewAttentionIcon"/><signal name="NewOverlayIcon"/>
<signal name="NewToolTip"/><signal name="NewStatus"><arg name="status" type="s"/></signal>
</interface></node>"""

MENU_XML = """<node><interface name="com.canonical.dbusmenu">
<property name="Version" type="u" access="read"/><property name="TextDirection" type="s" access="read"/>
<property name="Status" type="s" access="read"/><property name="IconThemePath" type="as" access="read"/>
<method name="GetLayout"><arg type="i" name="parentId" direction="in"/><arg type="i" name="recursionDepth" direction="in"/>
<arg type="as" name="propertyNames" direction="in"/><arg type="u" name="revision" direction="out"/>
<arg type="(ia{sv}av)" name="layout" direction="out"/></method>
<method name="GetGroupProperties"><arg type="ai" name="ids" direction="in"/><arg type="as" name="propertyNames" direction="in"/>
<arg type="a(ia{sv})" name="properties" direction="out"/></method>
<method name="GetProperty"><arg type="i" name="id" direction="in"/><arg type="s" name="name" direction="in"/>
<arg type="v" name="value" direction="out"/></method>
<method name="Event"><arg type="i" name="id" direction="in"/><arg type="s" name="eventId" direction="in"/>
<arg type="v" name="data" direction="in"/><arg type="u" name="timestamp" direction="in"/></method>
<method name="EventGroup"><arg type="a(isvu)" name="events" direction="in"/><arg type="ai" name="idErrors" direction="out"/></method>
<method name="AboutToShow"><arg type="i" name="id" direction="in"/><arg type="b" name="needUpdate" direction="out"/></method>
<method name="AboutToShowGroup"><arg type="ai" name="ids" direction="in"/><arg type="ai" name="updatesNeeded" direction="out"/>
<arg type="ai" name="idErrors" direction="out"/></method>
<signal name="ItemsPropertiesUpdated"><arg type="a(ia{sv})" name="updatedProps"/><arg type="a(ia(s))" name="removedProps"/></signal>
<signal name="LayoutUpdated"><arg type="u" name="revision"/><arg type="i" name="parent"/></signal>
<signal name="ItemActivationRequested"><arg type="i" name="id"/><arg type="u" name="timestamp"/></signal>
</interface></node>"""

_counter = itertools.count(1)


def surface_to_pixmap(surface):
    """cairo ARGB32 (native-endian, premultiplied) -> SNI pixmap (big-endian ARGB, straight)."""
    w, h = surface.get_width(), surface.get_height()
    stride = surface.get_stride()
    data = bytes(surface.get_data())
    out = bytearray()
    for y in range(h):
        row = data[y * stride:y * stride + w * 4]
        for x in range(w):
            b, g, r, a = row[x * 4:x * 4 + 4]
            if 0 < a < 255:
                r, g, b = (min(255, c * 255 // a) for c in (r, g, b))
            out += bytes((a, r, g, b))
    return w, h, bytes(out)


def render_icon(painter, sizes=(22, 32, 48)):
    out = []
    for s in sizes:
        surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, s, s)
        cr = cairo.Context(surf)
        cr.scale(s / 24, s / 24)
        painter(cr)
        surf.flush()
        out.append(surface_to_pixmap(surf))
    return out


class MenuItem:
    def __init__(self, label=None, cb=None, separator=False, checked=None, radio=False, enabled=True,
                 children=None, icon=None):
        self.label, self.cb, self.separator = label, cb, separator
        self.checked, self.radio, self.enabled = checked, radio, enabled
        self.children, self.icon = children or [], icon


def separator():
    return MenuItem(separator=True)    # always a fresh object: items are keyed by identity


class TrayIcon:
    """One StatusNotifierItem. `menu_fn()` returns a fresh list of MenuItem each time it opens."""

    def __init__(self, item_id, title, painter, menu_fn, on_activate=None):
        self.item_id, self.title = item_id, title
        self.menu_fn, self.on_activate = menu_fn, on_activate
        self.pixmaps = render_icon(painter)
        self.tooltip = (title, "")
        self.status = "Active"
        self.revision = 1
        self.items = {}
        self.conn = None
        self.reg_ids = []
        self.name_id = 0
        self.watch_id = 0
        self.bus_name = f"org.kde.StatusNotifierItem-{os.getpid()}-{next(_counter)}"
        self.sni_info = Gio.DBusNodeInfo.new_for_xml(SNI_XML).interfaces[0]
        self.menu_info = Gio.DBusNodeInfo.new_for_xml(MENU_XML).interfaces[0]
        self._build()

    # ── lifecycle ──
    def start(self):
        try:
            # a private connection per icon: each must export its own /StatusNotifierItem object
            addr = Gio.dbus_address_get_for_bus_sync(Gio.BusType.SESSION, None)
            self.conn = Gio.DBusConnection.new_for_address_sync(
                addr, Gio.DBusConnectionFlags.AUTHENTICATION_CLIENT |
                Gio.DBusConnectionFlags.MESSAGE_BUS_CONNECTION, None, None)
        except GLib.Error as e:
            print("tray: no session bus:", e, flush=True)
            return
        self.reg_ids.append(self.conn.register_object(
            "/StatusNotifierItem", self.sni_info, self._sni_call, self._sni_prop, None))
        self.reg_ids.append(self.conn.register_object(
            "/MenuBar", self.menu_info, self._menu_call, self._menu_prop, None))
        self.name_id = Gio.bus_own_name_on_connection(self.conn, self.bus_name, Gio.BusNameOwnerFlags.NONE,
                                                      None, None)
        self.watch_id = Gio.bus_watch_name_on_connection(
            self.conn, "org.kde.StatusNotifierWatcher", Gio.BusNameWatcherFlags.NONE,
            lambda *_: self._register(), None)

    def stop(self):
        if not self.conn:
            return
        for rid in self.reg_ids:
            self.conn.unregister_object(rid)
        self.reg_ids.clear()
        if self.name_id:
            Gio.bus_unown_name(self.name_id)
        if self.watch_id:
            Gio.bus_unwatch_name(self.watch_id)
        self.name_id = self.watch_id = 0
        try:
            self.conn.close_sync(None)     # makes the icon disappear right away
        except GLib.Error:
            pass
        self.conn = None

    def _register(self):
        if not self.conn:
            return
        self.conn.call("org.kde.StatusNotifierWatcher", "/StatusNotifierWatcher",
                       "org.kde.StatusNotifierWatcher", "RegisterStatusNotifierItem",
                       GLib.Variant("(s)", (self.bus_name,)), None, Gio.DBusCallFlags.NONE, -1, None, None)

    def _emit(self, path, iface, signal, params=None):
        if self.conn:
            self.conn.emit_signal(None, path, iface, signal, params)

    # ── updates ──
    def set_icon(self, painter):
        self.pixmaps = render_icon(painter)
        self._emit("/StatusNotifierItem", "org.kde.StatusNotifierItem", "NewIcon")

    def set_tooltip(self, title, text=""):
        self.tooltip = (title, text)
        self._emit("/StatusNotifierItem", "org.kde.StatusNotifierItem", "NewToolTip")

    def refresh_menu(self):
        self._build()
        self.revision += 1
        self._emit("/MenuBar", "com.canonical.dbusmenu", "LayoutUpdated", GLib.Variant("(ui)", (self.revision, 0)))

    # ── StatusNotifierItem ──
    def _sni_prop(self, _c, _s, _p, _i, name):
        pix = GLib.Variant("a(iiay)", self.pixmaps)
        values = {
            "Category": GLib.Variant("s", "ApplicationStatus"), "Id": GLib.Variant("s", self.item_id),
            "Title": GLib.Variant("s", self.title), "Status": GLib.Variant("s", self.status),
            "WindowId": GLib.Variant("i", 0), "IconName": GLib.Variant("s", ""),
            "IconThemePath": GLib.Variant("s", ""), "IconPixmap": pix,
            "OverlayIconName": GLib.Variant("s", ""), "AttentionIconName": GLib.Variant("s", ""),
            "AttentionIconPixmap": GLib.Variant("a(iiay)", []),
            "ToolTip": GLib.Variant("(sa(iiay)ss)", ("", [], self.tooltip[0], self.tooltip[1])),
            "ItemIsMenu": GLib.Variant("b", self.on_activate is None),
            "Menu": GLib.Variant("o", "/MenuBar"),
        }
        return values.get(name)

    def _sni_call(self, _c, _s, _p, _i, method, params, invocation):
        if method == "Activate" and self.on_activate:
            GLib.idle_add(self.on_activate)
        invocation.return_value(None)

    # ── dbusmenu ──
    def _build(self):
        self.items = {0: MenuItem(children=self.menu_fn())}
        ids = itertools.count(1)

        def walk(item):
            for ch in item.children:
                self.items[next(ids)] = ch
                walk(ch)
        walk(self.items[0])
        self._ids = {id(v): k for k, v in self.items.items()}

    def _props(self, item):
        p = {}
        if item.separator:
            p["type"] = GLib.Variant("s", "separator")
            return p
        if item.label is not None:
            p["label"] = GLib.Variant("s", item.label)
        p["enabled"] = GLib.Variant("b", bool(item.enabled))
        if item.checked is not None:
            p["toggle-type"] = GLib.Variant("s", "radio" if item.radio else "checkmark")
            p["toggle-state"] = GLib.Variant("i", 1 if item.checked else 0)
        if item.children:
            p["children-display"] = GLib.Variant("s", "submenu")
        if item.icon:
            p["icon-name"] = GLib.Variant("s", item.icon)
        return p

    def _layout(self, item_id, depth):
        item = self.items[item_id]
        kids = []
        if depth != 0:
            for ch in item.children:
                kids.append(GLib.Variant("(ia{sv}av)", self._layout(self._ids[id(ch)], depth - 1)))
        return (item_id, self._props(item) if item_id else {"children-display": GLib.Variant("s", "submenu")}, kids)

    def _menu_prop(self, _c, _s, _p, _i, name):
        return {"Version": GLib.Variant("u", 3), "TextDirection": GLib.Variant("s", "ltr"),
                "Status": GLib.Variant("s", "normal"), "IconThemePath": GLib.Variant("as", [])}.get(name)

    def _menu_call(self, _c, _s, _p, _i, method, params, invocation):
        args = params.unpack()
        if method == "GetLayout":
            parent, depth, _names = args
            if parent not in self.items:
                parent = 0
            invocation.return_value(GLib.Variant("(u(ia{sv}av))", (self.revision, self._layout(parent, depth))))
        elif method == "GetGroupProperties":
            ids, _names = args
            out = [(i, self._props(self.items[i])) for i in (ids or self.items.keys()) if i in self.items and i]
            invocation.return_value(GLib.Variant("(a(ia{sv}))", (out,)))
        elif method == "GetProperty":
            i, name = args
            v = self._props(self.items.get(i, MenuItem())).get(name, GLib.Variant("s", ""))
            invocation.return_value(GLib.Variant("(v)", (v,)))
        elif method == "Event":
            i, event, _data, _ts = args
            invocation.return_value(None)
            if event == "clicked" and i in self.items and self.items[i].cb:
                GLib.idle_add(self._fire, self.items[i].cb)
            return
        elif method == "EventGroup":
            for i, event, _d, _t in args[0]:
                if event == "clicked" and i in self.items and self.items[i].cb:
                    GLib.idle_add(self._fire, self.items[i].cb)
            invocation.return_value(GLib.Variant("(ai)", ([],)))
        elif method == "AboutToShow":
            if args[0] == 0:
                self._build()
                self.revision += 1
            invocation.return_value(GLib.Variant("(b)", (args[0] == 0,)))
        elif method == "AboutToShowGroup":
            self._build()
            self.revision += 1
            invocation.return_value(GLib.Variant("(aiai)", ([0], [])))
        else:
            invocation.return_value(None)

    def _fire(self, cb):
        try:
            cb()
        except Exception as e:
            print("tray action error:", e, flush=True)
        GLib.timeout_add(150, lambda: (self.refresh_menu(), False)[1])
        return False


# ── tray glyphs (drawn white, 24×24 units) ──
def paint_glasstoys(cr):
    from .glass import rounded_rect
    cr.set_source_rgba(1, 1, 1, 1)
    rounded_rect(cr, 3, 3, 18, 18, 5.5)
    cr.set_line_width(2)
    cr.stroke()
    cr.move_to(8, 16.5)
    cr.line_to(16.5, 8)
    cr.set_line_width(2.2)
    cr.set_line_cap(cairo.LINE_CAP_ROUND)
    cr.stroke()
    cr.arc(9, 9, 1.4, 0, 6.3)
    cr.fill()


def paint_cup(cr, active=True, timed=False):
    cr.set_source_rgba(1, 1, 1, 1 if active else 0.55)
    cr.set_line_width(2)
    cr.set_line_join(cairo.LINE_JOIN_ROUND)
    cr.move_to(4, 10)
    cr.line_to(17, 10)
    cr.line_to(16, 18)
    cr.curve_to(15.6, 20, 14.5, 21, 13, 21)
    cr.line_to(8, 21)
    cr.curve_to(6.5, 21, 5.4, 20, 5, 18)
    cr.close_path()
    if active:
        cr.fill_preserve()
    cr.stroke()
    cr.arc(18.2, 13.5, 2.4, -1.6, 1.6)
    cr.stroke()
    if active:
        cr.set_line_cap(cairo.LINE_CAP_ROUND)
        for x in (8, 12.5):
            cr.move_to(x, 7.5)
            cr.curve_to(x - 1.3, 6, x + 1.3, 4.5, x, 2.5)
            cr.stroke()
    if timed:
        cr.set_source_rgba(1, 1, 1, 1)
        cr.arc(19, 5, 3.6, 0, 6.3)
        cr.fill()
        cr.set_operator(cairo.OPERATOR_CLEAR)
        cr.move_to(19, 3)
        cr.line_to(19, 5)
        cr.line_to(20.5, 6)
        cr.set_line_width(1.2)
        cr.stroke()
        cr.set_operator(cairo.OPERATOR_OVER)
