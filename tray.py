"""A tray icon over D-Bus: StatusNotifierItem plus its dbusmenu, no GTK.

GTK4 has no tray of its own, and libayatana-appindicator is GTK3 — the two
can't be loaded in one process. What the Shell's AppIndicator extension talks
to is just two D-Bus interfaces, so this exports them directly with Gio:

- org.kde.StatusNotifierItem at /StatusNotifierItem — the icon. Left click is
  Activate, middle click SecondaryActivate (libayatana never exported a plain
  Activate, which is why the old tray needed a menu for everything).
- com.canonical.dbusmenu at /MenuBar — the right-click menu, a flat list of
  (label, callback) entries, None for a separator.

The item registers with org.kde.StatusNotifierWatcher and does so again
whenever a watcher (re)appears, so restarting the Shell or toggling the
extension brings the icon back.

Shared verbatim by quick_translate and notepanel: keep the copies in sync.
"""
import os
from gi.repository import Gio, GLib

ITEM_PATH = "/StatusNotifierItem"
MENU_PATH = "/MenuBar"
WATCHER_NAME = "org.kde.StatusNotifierWatcher"
WATCHER_PATH = "/StatusNotifierWatcher"

_ITEM_XML = """
<node>
  <interface name="org.kde.StatusNotifierItem">
    <property name="Category" type="s" access="read"/>
    <property name="Id" type="s" access="read"/>
    <property name="Title" type="s" access="read"/>
    <property name="Status" type="s" access="read"/>
    <property name="WindowId" type="i" access="read"/>
    <property name="IconName" type="s" access="read"/>
    <property name="IconThemePath" type="s" access="read"/>
    <property name="IconPixmap" type="a(iiay)" access="read"/>
    <property name="OverlayIconName" type="s" access="read"/>
    <property name="AttentionIconName" type="s" access="read"/>
    <property name="AttentionIconPixmap" type="a(iiay)" access="read"/>
    <property name="ToolTip" type="(sa(iiay)ss)" access="read"/>
    <property name="ItemIsMenu" type="b" access="read"/>
    <property name="Menu" type="o" access="read"/>
    <method name="ContextMenu"><arg type="i" direction="in"/><arg type="i" direction="in"/></method>
    <method name="Activate"><arg type="i" direction="in"/><arg type="i" direction="in"/></method>
    <method name="SecondaryActivate"><arg type="i" direction="in"/><arg type="i" direction="in"/></method>
    <method name="Scroll"><arg type="i" direction="in"/><arg type="s" direction="in"/></method>
    <method name="ProvideXdgActivationToken"><arg type="s" direction="in"/></method>
    <signal name="NewIcon"/>
    <signal name="NewTitle"/>
    <signal name="NewToolTip"/>
    <signal name="NewStatus"><arg type="s"/></signal>
  </interface>
</node>
"""

_MENU_XML = """
<node>
  <interface name="com.canonical.dbusmenu">
    <property name="Version" type="u" access="read"/>
    <property name="TextDirection" type="s" access="read"/>
    <property name="Status" type="s" access="read"/>
    <property name="IconThemePath" type="as" access="read"/>
    <method name="GetLayout">
      <arg type="i" direction="in"/><arg type="i" direction="in"/><arg type="as" direction="in"/>
      <arg type="u" direction="out"/><arg type="(ia{sv}av)" direction="out"/>
    </method>
    <method name="GetGroupProperties">
      <arg type="ai" direction="in"/><arg type="as" direction="in"/>
      <arg type="a(ia{sv})" direction="out"/>
    </method>
    <method name="GetProperty">
      <arg type="i" direction="in"/><arg type="s" direction="in"/><arg type="v" direction="out"/>
    </method>
    <method name="Event">
      <arg type="i" direction="in"/><arg type="s" direction="in"/>
      <arg type="v" direction="in"/><arg type="u" direction="in"/>
    </method>
    <method name="EventGroup">
      <arg type="a(isvu)" direction="in"/><arg type="ai" direction="out"/>
    </method>
    <method name="AboutToShow"><arg type="i" direction="in"/><arg type="b" direction="out"/></method>
    <method name="AboutToShowGroup">
      <arg type="ai" direction="in"/><arg type="ai" direction="out"/><arg type="ai" direction="out"/>
    </method>
    <signal name="ItemsPropertiesUpdated">
      <arg type="a(ia{sv})"/><arg type="a(ias)"/>
    </signal>
    <signal name="LayoutUpdated"><arg type="u"/><arg type="i"/></signal>
    <signal name="ItemActivationRequested"><arg type="i"/><arg type="u"/></signal>
  </interface>
</node>
"""


class Tray:
    """One tray icon. `menu` is a list of (label, callback) and None for a
    separator; `on_activate(token)` and `on_secondary_activate(token)` are the
    left and middle clicks, handed the XDG activation token the Shell sent
    for that click (or None), so the window they bring up can take the focus."""

    def __init__(self, item_id: str, title: str, icon_name: str, menu,
                 on_activate=None, on_secondary_activate=None):
        self._id = item_id
        self._title = title
        self._icon_name = icon_name
        self._menu = menu
        self._on_activate = on_activate
        self._on_secondary_activate = on_secondary_activate
        self._token: str | None = None
        self._bus_name = f"org.kde.StatusNotifierItem-{os.getpid()}-1"
        self._bus = None
        self._registrations = []
        self._owner_id = Gio.bus_own_name(
            Gio.BusType.SESSION, self._bus_name, Gio.BusNameOwnerFlags.NONE,
            self._on_bus_acquired, self._on_name_acquired, None)
        self._watch_id = None

    # ---- export ------------------------------------------------------

    def _on_bus_acquired(self, bus, _name):
        self._bus = bus
        item = Gio.DBusNodeInfo.new_for_xml(_ITEM_XML).interfaces[0]
        menu = Gio.DBusNodeInfo.new_for_xml(_MENU_XML).interfaces[0]
        self._registrations = [
            bus.register_object(ITEM_PATH, item, self._item_call, self._item_get, None),
            bus.register_object(MENU_PATH, menu, self._menu_call, self._menu_get, None),
        ]

    def _on_name_acquired(self, _bus, _name):
        # Registered once the name is ours, and again each time a watcher
        # shows up — the Shell restarting, or the extension being re-enabled.
        self._watch_id = Gio.bus_watch_name(
            Gio.BusType.SESSION, WATCHER_NAME, Gio.BusNameWatcherFlags.NONE,
            self._register, None)

    def _register(self, bus, _name, _owner):
        bus.call(WATCHER_NAME, WATCHER_PATH, WATCHER_NAME, "RegisterStatusNotifierItem",
                 GLib.Variant("(s)", (self._bus_name,)), None,
                 Gio.DBusCallFlags.NONE, -1, None, None)

    # ---- org.kde.StatusNotifierItem ---------------------------------

    def _item_get(self, _bus, _sender, _path, _iface, prop):
        values = {
            "Category": GLib.Variant("s", "ApplicationStatus"),
            "Id": GLib.Variant("s", self._id),
            "Title": GLib.Variant("s", self._title),
            "Status": GLib.Variant("s", "Active"),
            "WindowId": GLib.Variant("i", 0),
            "IconName": GLib.Variant("s", self._icon_name),
            "IconThemePath": GLib.Variant("s", ""),
            "IconPixmap": GLib.Variant("a(iiay)", []),
            "OverlayIconName": GLib.Variant("s", ""),
            "AttentionIconName": GLib.Variant("s", ""),
            "AttentionIconPixmap": GLib.Variant("a(iiay)", []),
            "ToolTip": GLib.Variant("(sa(iiay)ss)", ("", [], self._title, "")),
            "ItemIsMenu": GLib.Variant("b", False),
            "Menu": GLib.Variant("o", MENU_PATH),
        }
        return values.get(prop)

    def _item_call(self, _bus, _sender, _path, _iface, method, params, invocation):
        invocation.return_value(None)
        if method == "ProvideXdgActivationToken":
            # Sent right before the click it belongs to.
            self._token = params.unpack()[0] or None
        elif method == "Activate" and self._on_activate:
            self._on_activate(self._take_token())
        elif method == "SecondaryActivate" and self._on_secondary_activate:
            self._on_secondary_activate(self._take_token())

    def _take_token(self):
        token, self._token = self._token, None
        return token

    # ---- com.canonical.dbusmenu -------------------------------------

    def _menu_get(self, _bus, _sender, _path, _iface, prop):
        return {
            "Version": GLib.Variant("u", 3),
            "TextDirection": GLib.Variant("s", "ltr"),
            "Status": GLib.Variant("s", "normal"),
            "IconThemePath": GLib.Variant("as", []),
        }.get(prop)

    def _item_props(self, item_id: int) -> dict:
        if item_id == 0:
            return {"children-display": GLib.Variant("s", "submenu")}
        entry = self._menu[item_id - 1]
        if entry is None:
            return {"type": GLib.Variant("s", "separator")}
        return {"label": GLib.Variant("s", entry[0]),
                "enabled": GLib.Variant("b", True),
                "visible": GLib.Variant("b", True)}

    def _layout(self, item_id: int):
        children = ([GLib.Variant("(ia{sv}av)", self._layout(i))
                     for i in range(1, len(self._menu) + 1)] if item_id == 0 else [])
        return (item_id, self._item_props(item_id), children)

    def _valid(self, item_id: int) -> bool:
        return 0 <= item_id <= len(self._menu)

    def _menu_call(self, _bus, _sender, _path, _iface, method, params, invocation):
        args = params.unpack()
        if method == "GetLayout":
            parent = args[0] if self._valid(args[0]) else 0
            invocation.return_value(GLib.Variant(
                "(u(ia{sv}av))", (1, self._layout(parent))))
        elif method == "GetGroupProperties":
            ids = args[0] or range(len(self._menu) + 1)
            invocation.return_value(GLib.Variant(
                "(a(ia{sv}))", ([(i, self._item_props(i)) for i in ids if self._valid(i)],)))
        elif method == "GetProperty":
            value = self._item_props(args[0]).get(args[1]) if self._valid(args[0]) else None
            invocation.return_value(GLib.Variant("(v)", (value or GLib.Variant("s", ""),)))
        elif method == "Event":
            invocation.return_value(None)
            self._event(args[0], args[1])
        elif method == "EventGroup":
            for item_id, event, _data, _ts in args[0]:
                self._event(item_id, event)
            invocation.return_value(GLib.Variant("(ai)", ([],)))
        elif method == "AboutToShow":
            invocation.return_value(GLib.Variant("(b)", (False,)))
        elif method == "AboutToShowGroup":
            invocation.return_value(GLib.Variant("(aiai)", ([], [])))
        else:
            invocation.return_dbus_error("org.freedesktop.DBus.Error.UnknownMethod", method)

    def _event(self, item_id: int, event: str):
        if event != "clicked" or not 1 <= item_id <= len(self._menu):
            return
        entry = self._menu[item_id - 1]
        if entry is not None:
            # Off the D-Bus call: the callback may quit the main loop.
            GLib.idle_add(lambda: entry[1]() and False)
