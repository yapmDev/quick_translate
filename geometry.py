import gi
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, Gio, GLib

# The panel has no window decoration, so the user can neither move nor resize
# it. Its width is fixed and its height follows its content, up to a cap: both
# a share of the monitor holding the focused window. It is placed where a panel at the
# cap would be centered, and grows downward from there, so its top edge never
# moves while the content changes. Nothing about where it was is remembered.
WIDTH_PERCENT = 25
HEIGHT_PERCENT = 50


# The focused window is the Shell's to know: under XWayland a native Wayland
# window is invisible to us. The Focus Monitor extension (focus-monitor@yapmdev,
# ~/Projects/gnome-focus-monitor) answers over D-Bus, exported on the Shell's
# own connection. It is optional: without it, the pointer decides.
SHELL_BUS_NAME = "org.gnome.Shell"
SHELL_OBJECT_PATH = "/org/gnome/Shell/Extensions/FocusMonitor"
SHELL_INTERFACE = "dev.yapm.FocusMonitor1"
# Asked on the main loop, right before showing: a local call the Shell answers
# at once, or fails at once when the extension is not loaded. The timeout only
# matters if the Shell itself is stuck.
SHELL_TIMEOUT_MS = 250


def _focus_monitor(display: Gdk.Display) -> Gdk.Monitor | None:
    """The monitor holding the focused window, as the Focus Monitor extension
    reports it, or None when it can't be asked (extension missing or
    disabled)."""
    try:
        bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        reply = bus.call_sync(
            SHELL_BUS_NAME, SHELL_OBJECT_PATH, SHELL_INTERFACE, "GetGeometry",
            None, GLib.VariantType("(iiii)"), Gio.DBusCallFlags.NO_AUTO_START,
            SHELL_TIMEOUT_MS, None,
        )
    except GLib.Error:
        return None
    x, y, w, h = reply.unpack()
    # Mutter's monitor indices need not match GDK's, so the monitor is found by
    # its center, which lands in the same one in both layouts.
    return display.get_monitor_at_point(x + w // 2, y + h // 2)


def _current_monitor(display: Gdk.Display) -> Gdk.Monitor:
    """The monitor holding the focused window — where the user is working when
    they press the hotkey or click the tray. Without the Focus Monitor extension, the
    one under the pointer (as XWayland last saw it), then the primary."""
    monitor = _focus_monitor(display)
    if monitor is not None:
        return monitor
    seat = display.get_default_seat()
    pointer = seat.get_pointer() if seat else None
    if pointer is not None:
        _screen, px, py = pointer.get_position()
        monitor = display.get_monitor_at_point(px, py)
        if monitor is not None:
            return monitor
    return display.get_primary_monitor() or display.get_monitor(0)


def get_target_geometry() -> tuple[int, int, int, int]:
    """(x, y, width, max_height): the fixed width, the height cap, and the
    top-left corner of a panel at that cap centered on the current monitor."""
    display = Gdk.Display.get_default()
    monitor = _current_monitor(display)
    geo = monitor.get_geometry()
    work = monitor.get_workarea()
    area = work if work.height > 0 else geo

    # A share of the whole monitor, but never past the work area (panels,
    # docks), and centered within it.
    w = min(int(geo.width * WIDTH_PERCENT / 100), area.width)
    h = min(int(geo.height * HEIGHT_PERCENT / 100), area.height)

    x = area.x + (area.width - w) // 2
    y = area.y + (area.height - h) // 2

    return x, y, w, h


def apply_geometry(window, x: int, y: int, w: int):
    # The window is not resizable, so GTK keeps it at its content's natural
    # size: the width request pins the width. The height cap is not the
    # window's — a geometry hint doesn't hold a non-resizable window back — but
    # the view's own (TranslateView.set_max_height). Set again on every show,
    # since the monitor can differ.
    window.set_size_request(w, -1)
    window.move(x, y)
