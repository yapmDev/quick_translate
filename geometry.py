import gi
gi.require_version("Gdk", "4.0")
from gi.repository import Gdk, Gio, GLib

# The panel has no window decoration, so the user can neither move nor resize
# it. Its width is fixed and its height follows its content, up to a cap: both
# a share of the monitor it is about to open on. Where it goes is the
# compositor's call — a native Wayland window can't place itself — and mutter
# centers a window being mapped on its current monitor, the one under the
# pointer, so that is the monitor the size is a share of.
WIDTH_PERCENT = 25
HEIGHT_PERCENT = 50


# Mutter's current monitor is the Shell's to know. The Focus Monitor extension
# (focus-monitor@yapmdev, ~/Projects/gnome-focus-monitor) answers over D-Bus
# (GetGeometry), exported on the Shell's own connection. It is optional:
# without it, the first monitor GDK lists decides.
SHELL_BUS_NAME = "org.gnome.Shell"
SHELL_OBJECT_PATH = "/org/gnome/Shell/Extensions/FocusMonitor"
SHELL_INTERFACE = "dev.yapm.FocusMonitor1"
# Asked on the main loop, right before showing: a local call the Shell answers
# at once, or fails at once when the extension is not loaded. The timeout only
# matters if the Shell itself is stuck.
SHELL_TIMEOUT_MS = 250


def _current_monitor_size() -> tuple[int, int] | None:
    """(width, height) of mutter's current monitor — the one under the
    pointer, where the panel will open — as the Focus Monitor extension
    reports it, or None when it can't be asked."""
    try:
        bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        reply = bus.call_sync(
            SHELL_BUS_NAME, SHELL_OBJECT_PATH, SHELL_INTERFACE, "GetGeometry",
            None, GLib.VariantType("(iiii)"), Gio.DBusCallFlags.NO_AUTO_START,
            SHELL_TIMEOUT_MS, None,
        )
    except GLib.Error:
        return None
    _x, _y, w, h = reply.unpack()
    return (w, h) if w > 0 and h > 0 else None


def _fallback_monitor_size() -> tuple[int, int]:
    monitors = Gdk.Display.get_default().get_monitors()
    if monitors.get_n_items():
        geo = monitors.get_item(0).get_geometry()
        return geo.width, geo.height
    return 1920, 1080


def get_target_size() -> tuple[int, int]:
    """(width, max_height): the fixed width and the height cap, as shares of
    the monitor the panel opens on."""
    mw, mh = _current_monitor_size() or _fallback_monitor_size()
    return int(mw * WIDTH_PERCENT / 100), int(mh * HEIGHT_PERCENT / 100)
