"""Tray icon as a StatusNotifierItem with a com.canonical.dbusmenu menu.

GTK 4 has no tray icon of its own. StatusNotifierItem is the D-Bus protocol used by waybar,
KDE and other panels; this module implements it with Gio only.
"""

import os
from dataclasses import dataclass
from dataclasses import field
from typing import Callable

import cairo
from gi.repository import Gio
from gi.repository import GLib

WATCHER = "org.kde.StatusNotifierWatcher"
WATCHER_PATH = "/StatusNotifierWatcher"
ITEM_PATH = "/StatusNotifierItem"
MENU_PATH = "/MenuBar"

ITEM_XML = """
<node>
  <interface name="org.kde.StatusNotifierItem">
    <property name="Category" type="s" access="read"/>
    <property name="Id" type="s" access="read"/>
    <property name="Title" type="s" access="read"/>
    <property name="Status" type="s" access="read"/>
    <property name="WindowId" type="i" access="read"/>
    <property name="IconName" type="s" access="read"/>
    <property name="IconPixmap" type="a(iiay)" access="read"/>
    <property name="OverlayIconName" type="s" access="read"/>
    <property name="AttentionIconName" type="s" access="read"/>
    <property name="ToolTip" type="(sa(iiay)ss)" access="read"/>
    <property name="ItemIsMenu" type="b" access="read"/>
    <property name="Menu" type="o" access="read"/>
    <method name="ContextMenu"><arg name="x" type="i" direction="in"/><arg name="y" type="i" direction="in"/></method>
    <method name="Activate"><arg name="x" type="i" direction="in"/><arg name="y" type="i" direction="in"/></method>
    <method name="SecondaryActivate"><arg name="x" type="i" direction="in"/><arg name="y" type="i" direction="in"/></method>
    <method name="Scroll"><arg name="delta" type="i" direction="in"/><arg name="orientation" type="s" direction="in"/></method>
    <signal name="NewTitle"/>
    <signal name="NewIcon"/>
    <signal name="NewToolTip"/>
    <signal name="NewStatus"><arg name="status" type="s"/></signal>
  </interface>
</node>
"""

MENU_XML = """
<node>
  <interface name="com.canonical.dbusmenu">
    <property name="Version" type="u" access="read"/>
    <property name="TextDirection" type="s" access="read"/>
    <property name="Status" type="s" access="read"/>
    <property name="IconThemePath" type="as" access="read"/>
    <method name="GetLayout">
      <arg type="i" name="parentId" direction="in"/>
      <arg type="i" name="recursionDepth" direction="in"/>
      <arg type="as" name="propertyNames" direction="in"/>
      <arg type="u" name="revision" direction="out"/>
      <arg type="(ia{sv}av)" name="layout" direction="out"/>
    </method>
    <method name="GetGroupProperties">
      <arg type="ai" name="ids" direction="in"/>
      <arg type="as" name="propertyNames" direction="in"/>
      <arg type="a(ia{sv})" name="properties" direction="out"/>
    </method>
    <method name="GetProperty">
      <arg type="i" name="id" direction="in"/>
      <arg type="s" name="name" direction="in"/>
      <arg type="v" name="value" direction="out"/>
    </method>
    <method name="Event">
      <arg type="i" name="id" direction="in"/>
      <arg type="s" name="eventId" direction="in"/>
      <arg type="v" name="data" direction="in"/>
      <arg type="u" name="timestamp" direction="in"/>
    </method>
    <method name="EventGroup">
      <arg type="a(isvu)" name="events" direction="in"/>
      <arg type="ai" name="idErrors" direction="out"/>
    </method>
    <method name="AboutToShow">
      <arg type="i" name="id" direction="in"/>
      <arg type="b" name="needUpdate" direction="out"/>
    </method>
    <method name="AboutToShowGroup">
      <arg type="ai" name="ids" direction="in"/>
      <arg type="ai" name="updatesNeeded" direction="out"/>
      <arg type="ai" name="idErrors" direction="out"/>
    </method>
    <signal name="ItemsPropertiesUpdated">
      <arg type="a(ia{sv})" name="updatedProps"/>
      <arg type="a(ias)" name="removedProps"/>
    </signal>
    <signal name="LayoutUpdated">
      <arg type="u" name="revision"/>
      <arg type="i" name="parent"/>
    </signal>
  </interface>
</node>
"""

STATUS_COLORS = {
    "running": (0.30, 0.78, 0.40),
    "stopped": (0.55, 0.55, 0.55),
    "failed": (0.90, 0.25, 0.25),
    "busy": (0.95, 0.70, 0.20),
}


@dataclass
class MenuItem:
    label: str = ""
    callback: Callable[[], None] | None = None
    enabled: bool = True
    separator: bool = False
    item_id: int = field(default=0)


def draw_icon(size: int, status: str) -> bytes:
    """The tray icon as ARGB32 in network byte order: a small deck with a status dot."""
    surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, size, size)
    context = cairo.Context(surface)
    scale = size / 22
    context.scale(scale, scale)

    def rounded(x, y, width, height, radius):
        context.new_sub_path()
        context.arc(x + width - radius, y + radius, radius, -1.5708, 0)
        context.arc(x + width - radius, y + height - radius, radius, 0, 1.5708)
        context.arc(x + radius, y + height - radius, radius, 1.5708, 3.1416)
        context.arc(x + radius, y + radius, radius, 3.1416, 4.7124)
        context.close_path()

    rounded(1, 3, 20, 15, 3)
    context.set_source_rgb(0.13, 0.13, 0.13)
    context.fill_preserve()
    context.set_source_rgb(0.85, 0.85, 0.85)
    context.set_line_width(1.2)
    context.stroke()
    context.set_source_rgb(0.85, 0.85, 0.85)
    for row in range(2):
        for column in range(3):
            rounded(4 + column * 5, 6 + row * 5, 4, 4, 0.8)
            context.fill()
    context.arc(17.5, 17.5, 4, 0, 6.2832)
    context.set_source_rgb(0.13, 0.13, 0.13)
    context.fill()
    context.arc(17.5, 17.5, 3, 0, 6.2832)
    context.set_source_rgb(*STATUS_COLORS.get(status, STATUS_COLORS["stopped"]))
    context.fill()
    surface.flush()

    # Cairo stores premultiplied native-endian pixels; the protocol wants straight ARGB bytes.
    data = surface.get_data()
    little_endian = int.from_bytes(b"\x01\x00", "little") == 1
    out = bytearray(len(data))
    for index in range(0, len(data), 4):
        if little_endian:
            blue, green, red, alpha = data[index : index + 4]
        else:
            alpha, red, green, blue = data[index : index + 4]
        if 0 < alpha < 255:
            red, green, blue = (min(255, channel * 255 // alpha) for channel in (red, green, blue))
        out[index : index + 4] = bytes((alpha, red, green, blue))
    return bytes(out)


class TrayIcon:
    """A tray icon with a tooltip and a menu.

    `on_activate` runs on a left click. `menu_builder` returns the menu items and is called
    whenever the panel asks for the menu, so the menu always shows the current state.
    """

    def __init__(self, app_id: str, title: str, on_activate, menu_builder):
        self.app_id = app_id
        self.title = title
        self.on_activate = on_activate
        self.menu_builder = menu_builder
        self.status = "stopped"
        self.tooltip = title
        self.registered = False
        self.on_registered_changed: Callable[[bool], None] | None = None
        self._items: dict[int, MenuItem] = {}
        self._revision = 1
        self._pixmaps = {}
        self._bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        self._name = f"org.kde.StatusNotifierItem-{os.getpid()}-1"
        item_info = Gio.DBusNodeInfo.new_for_xml(ITEM_XML).interfaces[0]
        menu_info = Gio.DBusNodeInfo.new_for_xml(MENU_XML).interfaces[0]
        self._registrations = [
            self._bus.register_object(ITEM_PATH, item_info, self._on_item_call, self._item_property),
            self._bus.register_object(MENU_PATH, menu_info, self._on_menu_call, self._menu_property),
        ]
        self._owner = Gio.bus_own_name_on_connection(
            self._bus, self._name, Gio.BusNameOwnerFlags.NONE, None, None
        )
        # Register now and again whenever the panel (the watcher) restarts.
        self._watch = Gio.bus_watch_name_on_connection(
            self._bus, WATCHER, Gio.BusNameWatcherFlags.NONE,
            self._on_watcher_appeared, self._on_watcher_vanished,
        )

    def close(self):
        Gio.bus_unwatch_name(self._watch)
        Gio.bus_unown_name(self._owner)
        for registration in self._registrations:
            self._bus.unregister_object(registration)

    # updates from the application

    def update(self, status: str, tooltip: str):
        changed_icon = status != self.status
        changed_tooltip = tooltip != self.tooltip
        self.status, self.tooltip = status, tooltip
        if changed_icon:
            self._emit_item("NewIcon")
        if changed_tooltip:
            self._emit_item("NewToolTip")
        self.menu_changed()

    def menu_changed(self):
        self._revision += 1
        self._bus.emit_signal(
            None, MENU_PATH, "com.canonical.dbusmenu", "LayoutUpdated",
            GLib.Variant("(ui)", (self._revision, 0)),
        )

    def _emit_item(self, signal):
        self._bus.emit_signal(None, ITEM_PATH, "org.kde.StatusNotifierItem", signal, None)

    # registration

    def _set_registered(self, registered: bool):
        if registered != self.registered:
            self.registered = registered
            if self.on_registered_changed:
                self.on_registered_changed(registered)

    def _on_watcher_appeared(self, bus, _name, _owner):
        def done(bus, result):
            try:
                bus.call_finish(result)
            except GLib.Error:
                self._set_registered(False)
                return
            self._set_registered(True)

        bus.call(
            WATCHER, WATCHER_PATH, WATCHER, "RegisterStatusNotifierItem",
            GLib.Variant("(s)", (self._name,)), None, Gio.DBusCallFlags.NONE, -1, None, done,
        )

    def _on_watcher_vanished(self, *_):
        self._set_registered(False)

    # org.kde.StatusNotifierItem

    def _pixmap(self):
        if self.status not in self._pixmaps:
            self._pixmaps[self.status] = [
                (size, size, draw_icon(size, self.status)) for size in (22, 32, 48)
            ]
        return self._pixmaps[self.status]

    def _item_property(self, _bus, _sender, _path, _interface, name):
        values = {
            "Category": GLib.Variant("s", "ApplicationStatus"),
            "Id": GLib.Variant("s", self.app_id),
            "Title": GLib.Variant("s", self.title),
            "Status": GLib.Variant("s", "Active"),
            "WindowId": GLib.Variant("i", 0),
            "IconName": GLib.Variant("s", ""),
            "IconPixmap": GLib.Variant("a(iiay)", self._pixmap()),
            "OverlayIconName": GLib.Variant("s", ""),
            "AttentionIconName": GLib.Variant("s", ""),
            "ToolTip": GLib.Variant("(sa(iiay)ss)", ("", [], self.title, self.tooltip)),
            "ItemIsMenu": GLib.Variant("b", False),
            "Menu": GLib.Variant("o", MENU_PATH),
        }
        return values.get(name)

    def _on_item_call(self, _bus, _sender, _path, _interface, method, _parameters, invocation):
        if method in ("Activate", "SecondaryActivate"):
            GLib.idle_add(self._run, self.on_activate)
        invocation.return_value(None)

    # com.canonical.dbusmenu

    def _menu_property(self, _bus, _sender, _path, _interface, name):
        return {
            "Version": GLib.Variant("u", 3),
            "TextDirection": GLib.Variant("s", "ltr"),
            "Status": GLib.Variant("s", "normal"),
            "IconThemePath": GLib.Variant("as", []),
        }.get(name)

    def _build_items(self):
        self._items = {}
        for item_id, item in enumerate(self.menu_builder(), start=1):
            item.item_id = item_id
            self._items[item_id] = item

    @staticmethod
    def _item_properties(item: MenuItem) -> dict:
        if item.separator:
            return {"type": GLib.Variant("s", "separator")}
        return {
            "label": GLib.Variant("s", item.label.replace("_", "__")),
            "enabled": GLib.Variant("b", item.enabled),
            "visible": GLib.Variant("b", True),
        }

    def _layout(self):
        children = [
            GLib.Variant("(ia{sv}av)", (item_id, self._item_properties(item), []))
            for item_id, item in self._items.items()
        ]
        root = {"children-display": GLib.Variant("s", "submenu")}
        return (0, root, children)

    def _on_menu_call(self, _bus, _sender, _path, _interface, method, parameters, invocation):
        if method == "GetLayout":
            self._build_items()
            invocation.return_value(
                GLib.Variant("(u(ia{sv}av))", (self._revision, self._layout()))
            )
        elif method == "GetGroupProperties":
            ids = parameters.unpack()[0]
            if not self._items:
                self._build_items()
            result = [
                (item_id, self._item_properties(self._items[item_id]))
                for item_id in (ids or list(self._items))
                if item_id in self._items
            ]
            invocation.return_value(GLib.Variant("(a(ia{sv}))", (result,)))
        elif method == "GetProperty":
            item_id, name = parameters.unpack()
            properties = self._item_properties(self._items[item_id]) if item_id in self._items else {}
            invocation.return_value(GLib.Variant("(v)", (properties.get(name, GLib.Variant("s", "")),)))
        elif method == "Event":
            item_id, event_id, _data, _timestamp = parameters.unpack()
            self._event(item_id, event_id)
            invocation.return_value(None)
        elif method == "EventGroup":
            events = parameters.unpack()[0]
            for item_id, event_id, _data, _timestamp in events:
                self._event(item_id, event_id)
            invocation.return_value(GLib.Variant("(ai)", ([],)))
        elif method == "AboutToShow":
            invocation.return_value(GLib.Variant("(b)", (False,)))
        elif method == "AboutToShowGroup":
            invocation.return_value(GLib.Variant("(aiai)", ([], [])))
        else:
            invocation.return_dbus_error("org.freedesktop.DBus.Error.UnknownMethod", method)

    def _event(self, item_id: int, event_id: str):
        # Judge the click by the current state, not by the menu the panel fetched earlier.
        self._build_items()
        item = self._items.get(item_id)
        if event_id == "clicked" and item and item.callback and item.enabled:
            GLib.idle_add(self._run, item.callback)

    @staticmethod
    def _run(callback):
        callback()
        return False
