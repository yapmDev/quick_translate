import gi
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk

# The panel has no window decoration, so the user can neither move nor resize
# it. Its width is fixed and its height follows its content, up to a cap: both
# a share of the monitor the pointer is on. It is placed where a panel at the
# cap would be centered, and grows downward from there, so its top edge never
# moves while the content changes. Nothing about where it was is remembered.
WIDTH_PERCENT = 25
HEIGHT_PERCENT = 50


def _current_monitor(display: Gdk.Display) -> Gdk.Monitor:
    """The monitor under the pointer — the one the user is looking at when
    they press the hotkey or click the tray — falling back to the primary."""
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
