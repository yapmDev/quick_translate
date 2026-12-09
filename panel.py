import gi
gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
gi.require_version("GdkX11", "3.0")
from gi.repository import Gtk, Gdk, GdkX11, GLib
from pathlib import Path
import time
import clipboard as clipboard_mod
import geometry as geometry_mod
from design import add_classes
from widgets import TranslateView


class TranslatorPanel(Gtk.Window):
    def __init__(self):
        super().__init__(type=Gtk.WindowType.TOPLEVEL)
        self.set_name("panel-root")
        # Rounded corners. The window itself paints nothing (RGBA visual,
        # app-paintable, transparent ground) and the view inside it is the
        # rounded surface. Being app-paintable is what matters: otherwise the
        # X server fills the window's whole rectangle with the theme's ground
        # before GTK draws, and the corners outside the curve show. Without a
        # compositor there is no transparency to be had, so the panel falls
        # back to a square window with an edge.
        screen = self.get_screen()
        visual = screen.get_rgba_visual()
        rounded = visual is not None and screen.is_composited()
        if rounded:
            self.set_visual(visual)
            self.set_app_paintable(True)
            add_classes(self, "ds-window-clear")
        else:
            add_classes(self, "ds-window", "ds-frame")
        self.set_title("Quick Translate")
        # No decoration and a fixed size: the panel can't be moved or resized
        # by hand, it just comes up centered every time (geometry.py).
        self.set_decorated(False)
        self.set_resizable(False)
        self.set_type_hint(Gdk.WindowTypeHint.NORMAL)

        self._pending_position = False
        self._hidden_at: float = 0.0
        self._focus_lost_at: float = 0.0

        self._load_css()
        self.view = TranslateView()
        # The full language list takes the view's place rather than opening a
        # window of its own (see language_chooser.py): two pages, of which the
        # panel is as tall as the one on screen.
        self._pages = Gtk.Stack()
        self._pages.set_vhomogeneous(False)
        self._pages.add_named(self.view, "translate")
        self.view.show_languages = self._show_languages
        if rounded:
            add_classes(self._pages, "ds-dialog")
        self.add(self._pages)
        self._position_panel()

        self.connect("key-press-event", self._on_key_press)
        self.connect("map-event", self._on_map_event)
        self.connect("delete-event", self._on_delete_event)
        self.connect("focus-out-event", self._on_focus_out)

    def _load_css(self):
        # style.css @imports base.css, the design system, so one provider
        # carries both in a fixed cascade order.
        css_path = Path(__file__).parent / "style.css"
        provider = Gtk.CssProvider()
        provider.load_from_path(str(css_path))
        Gtk.StyleContext.add_provider_for_screen(
            Gdk.Screen.get_default(),
            provider,
            Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION,
        )

    def _position_panel(self):
        self._geometry = geometry_mod.get_target_geometry()
        self._apply_geometry(*self._geometry)
        self._pending_position = True

    def _on_map_event(self, _widget, _event):
        # Some window managers ignore the move/resize issued before the window
        # is fully mapped, so it is applied a second time right after mapping.
        if self._pending_position:
            self._pending_position = False
            GLib.timeout_add(80, self._reapply_geometry)
        return False

    def _reapply_geometry(self):
        # The same geometry, not a fresh one: by now the focused window is the
        # panel itself, so asking again would confirm wherever the window
        # manager first put it rather than where it was meant to go.
        self._apply_geometry(*self._geometry)
        return False

    def _apply_geometry(self, x: int, y: int, w: int, max_h: int):
        self.view.set_max_height(max_h)
        geometry_mod.apply_geometry(self, x, y, w)

    def _show_languages(self, chooser):
        self._pages.add_named(chooser, "languages")
        chooser.show_all()
        self._pages.set_visible_child(chooser)
        chooser.focus_search()

    def _on_key_press(self, _widget, event):
        page = self._pages.get_visible_child()
        if page is not self.view:
            # The language list: its keys are its own (Escape goes back to the
            # translation, not out of the panel), and the view's shortcuts
            # would press buttons that aren't on screen.
            return page.handle_key(event)
        if event.keyval == Gdk.KEY_Escape:
            self._hide()
            return True
        if event.keyval in (Gdk.KEY_Return, Gdk.KEY_KP_Enter):
            mods = event.state & Gtk.accelerator_get_default_mod_mask()
            if mods == Gdk.ModifierType.CONTROL_MASK:
                self.view.translate_now()
                return True
        # Handled here, on the window, so it runs before the focused text box
        # gets the key.
        return self.view.handle_shortcut(event)

    def _on_delete_event(self, _widget, _event):
        self._hide()
        return True

    def _on_focus_out(self, _widget, _event):
        self._focus_lost_at = time.monotonic()
        return False

    def _hide(self):
        # Every hide path goes through here, so it is the only place audio has
        # to be silenced: a panel that is gone must not still be talking.
        self.view.stop_audio()
        # Opening the panel is about a translation: it comes back on that page.
        self.view.close_chooser()
        self._hidden_at = time.monotonic()
        self.hide()

    def _request_focus(self):
        gdk_win = self.get_window()
        if gdk_win:
            try:
                ts = GdkX11.x11_get_server_time(gdk_win)
            except Exception:
                ts = Gdk.CURRENT_TIME
            gdk_win.focus(ts)
        self.view.take_focus()
        return False

    def _prefill_from_clipboard(self, clear_if_stale: bool):
        clipboard_mod.request_fresh_text(
            lambda text: self._on_fresh_clipboard(text, clear_if_stale))
        return False

    def _on_fresh_clipboard(self, text: str, clear_if_stale: bool):
        # The answer comes from another process, so by now the panel may be
        # gone again or the user may already be typing that very text.
        if not self.get_visible():
            return
        if text == self.view.get_source_text():
            # Reopened on the copy it already holds: the answer is what is
            # wanted again, so the source folds as if it had just been pasted.
            if text:
                self.view.collapse_source()
            return
        # Hiding the panel does not empty it, so an opening with nothing recent
        # enough to paste would otherwise come up showing the previous session —
        # which reads as a stale copy being pasted. Opening it means "translate
        # what I just copied", so no recent copy means a clean panel. Only on an
        # opening, though: re-summoning a panel that is already up must not wipe
        # what the user is in the middle of typing.
        if not text and not clear_if_stale:
            return
        # Empty text runs the translation too — that is what clears the
        # translation, the status and the detection in one go, with no request.
        # A new text is detected afresh: a source picked by hand was about the
        # one this replaces.
        self.view.reset_source()
        self.view.set_source_text(text)
        self.view.translate_now()
        # Brought in from the clipboard to be read, not typed: the source folds
        # out of the answer's way. An empty box takes the focus, for typing.
        if text:
            self.view.collapse_source()
        else:
            self.view.focus_source()

    def _show(self):
        self._position_panel()
        self.show_all()
        self.present()
        GLib.idle_add(self._request_focus)
        # Opening the panel means "translate what I just copied" whenever there
        # is something recent enough to qualify, and a clean slate when there
        # is not.
        GLib.idle_add(self._prefill_from_clipboard, True)

    def summon(self):
        """Hotkey entry point: always come up, never toggle off.

        Re-triggering it re-reads the clipboard rather than hiding the panel —
        the hotkey is pressed right after copying something, so the intent is
        always "translate this", never "go away".
        """
        if not self.get_visible():
            self._show()
            return
        # "Translate this" is about the translation page.
        self.view.close_chooser()
        self.present()
        GLib.idle_add(self._request_focus)
        GLib.idle_add(self._prefill_from_clipboard, False)

    def toggle(self):
        if self.get_visible():
            # Without keep-above the panel stays visible but buried behind
            # whatever window took the focus, which reads as "hidden" — in that
            # case the toggle must raise it, not hide it. The focus-out caused
            # by the tray click itself lands a few ms before this call, so a
            # very recent focus loss still counts as "was on top". Raising is
            # not opening, so it does not touch what is already in the boxes.
            if not self.has_toplevel_focus() and time.monotonic() - self._focus_lost_at > 0.3:
                self.present()
                GLib.idle_add(self._request_focus)
                return
            self._hide()
        else:
            # A tray click that hides the panel must not immediately re-show it.
            if time.monotonic() - self._hidden_at < 0.3:
                return
            self._show()
