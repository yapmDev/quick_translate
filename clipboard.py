import gi
gi.require_version("Gdk", "4.0")
from gi.repository import Gdk, GLib, GObject

# The clipboard text the panel last saw: the one it was last opened on, or the
# one it copied itself. A copy is "new" when the clipboard holds anything else.
#
# This used to be a clock (a copy made less than 30 s ago), stamped on every
# owner change. That needs to hear about copies made while another app has the
# focus, which a native Wayland client never does: the compositor only hands
# the selection to the client with keyboard focus, as it gets the focus. So the
# panel can only compare what it finds on opening with what it saw before.
# The consequences: the first opening after the service starts takes whatever
# is in the clipboard, however old, and copying the very same text again does
# not count as new.
_last_seen: str | None = None


def _clipboard() -> Gdk.Clipboard:
    return Gdk.Display.get_default().get_clipboard()


def mark_seen(text: str):
    """Remember `text` as already dealt with — the app's own copies, so that
    reopening the panel doesn't paste its own translation back in."""
    global _last_seen
    _last_seen = text


def set_text(text: str):
    """Put `text` on the clipboard, as the app's own copy."""
    _clipboard().set_content(Gdk.ContentProvider.new_for_value(
        GObject.Value(GObject.TYPE_STRING, text)))
    mark_seen(text)


def request_fresh_text(callback):
    """Hand `callback` the clipboard text if it is new since the panel last
    saw it, or "" otherwise.

    Ask only while a window of the app has the focus: before that, the
    compositor hasn't told this process what is in the clipboard. Reading is
    asynchronous — the owner is another process — so the answer comes later.
    """
    clipboard = _clipboard()
    if clipboard.get_formats().contain_gtype(GObject.TYPE_STRING):
        clipboard.read_text_async(None, _on_text, callback)
    else:
        GLib.idle_add(lambda: callback("") and False)


def _on_text(clipboard, result, callback):
    try:
        text = clipboard.read_text_finish(result) or ""
    except GLib.Error:
        text = ""
    global _last_seen
    fresh = text.strip() and text != _last_seen
    _last_seen = text
    callback(text if fresh else "")
