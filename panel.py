import gi
gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
from gi.repository import Adw, Gtk, Gdk, GLib
from pathlib import Path
import time
import geometry as geometry_mod
from design import add_classes
from widgets import TranslateView


class TranslatorPanel(Adw.Window):
    def __init__(self):
        super().__init__()
        self.set_title("Quick Translate")
        # A normal window with the default decoration. Not resizable: its
        # height follows its content (up to a cap), which only a window GTK
        # sizes to its natural height does. Where it comes up is the
        # compositor's call.
        self.set_resizable(False)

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
        # The frame Lyra has: a flat header bar on the window's own ground, no
        # separator line under it — what Adw.ToolbarView gives by default.
        toolbar = Adw.ToolbarView(content=self._pages)
        toolbar.add_top_bar(Adw.HeaderBar())
        self.set_content(toolbar)
        self._apply_size()

        # Capture phase: the window sees a key before the focused text box
        # does, which is what lets the shortcuts take keys the boxes would
        # otherwise use.
        keys = Gtk.EventControllerKey()
        keys.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        keys.connect("key-pressed", self._on_key_press)
        self.add_controller(keys)
        self.connect("close-request", self._on_close_request)
        self.connect("notify::is-active", self._on_active_changed)

    def _load_css(self):
        # style.css @imports base.css, the design system, so one provider
        # carries both in a fixed cascade order.
        css_path = Path(__file__).parent / "style.css"
        provider = Gtk.CssProvider()
        provider.load_from_path(str(css_path))
        Gtk.StyleContext.add_provider_for_display(
            Gdk.Display.get_default(),
            provider,
            Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION,
        )

    def _apply_size(self):
        # The window is not resizable, so GTK keeps it at its content's natural
        # size: the width request pins the width. The height cap is the view's
        # own (TranslateView.set_max_height). Set again on every show, since
        # the monitor can differ.
        width, max_height = geometry_mod.get_target_size()
        self.view.set_max_height(max_height)
        self.set_size_request(width, -1)

    def _show_languages(self, chooser):
        self._pages.add_named(chooser, "languages")
        self._pages.set_visible_child(chooser)
        chooser.focus_search()

    def _on_key_press(self, _controller, keyval, _keycode, state):
        page = self._pages.get_visible_child()
        if page is not self.view:
            # The language list: its keys are its own (Escape goes back to the
            # translation, not out of the panel), and the view's shortcuts
            # would press buttons that aren't on screen.
            return page.handle_key(keyval)
        if keyval == Gdk.KEY_Escape:
            self._hide()
            return True
        if keyval in (Gdk.KEY_Return, Gdk.KEY_KP_Enter):
            mods = state & Gtk.accelerator_get_default_mod_mask()
            if mods == Gdk.ModifierType.CONTROL_MASK:
                self.view.translate_now()
                return True
        return self.view.handle_shortcut(keyval, state)

    def _on_close_request(self, _window):
        self._hide()
        return True

    def _on_active_changed(self, _window, _pspec):
        if not self.is_active():
            self._focus_lost_at = time.monotonic()

    def _hide(self):
        # Every hide path goes through here, so it is the only place audio has
        # to be silenced: a panel that is gone must not still be talking.
        self.view.stop_audio()
        # Opening the panel is about a translation: it comes back on that page.
        self.view.close_chooser()
        self._hidden_at = time.monotonic()
        self.set_visible(False)

    def _show(self, token: str | None, fresh: bool):
        """Map the panel with the focus in the source box. An opening
        (`fresh`) starts empty, ready for a paste; a raise leaves the boxes be.

        A window that is already up can't take the focus back on Wayland
        without a token the compositor issued for a user action — but a window
        being mapped gets it. So raising a panel that is up but buried goes
        through an unmap first, which keeps everything in it."""
        if self.get_visible():
            self.set_visible(False)
        self._apply_size()
        if token:
            self.set_startup_id(token)
        if fresh:
            # Hiding the panel does not empty it; opening it is about a new
            # text, so it comes up clean rather than on the last session.
            self.view.clear()
        self.present()
        GLib.idle_add(self._take_focus)

    def _take_focus(self):
        self.view.take_focus()
        return False

    def toggle(self, token: str | None = None):
        if self.get_visible():
            # Without keep-above the panel stays visible but buried behind
            # whatever window took the focus, which reads as "hidden" — in that
            # case the toggle must raise it, not hide it. The focus-out caused
            # by the tray click itself lands a few ms before this call, so a
            # very recent focus loss still counts as "was on top". Raising is
            # not opening, so it never wipes what is in the boxes.
            if not self.is_active() and time.monotonic() - self._focus_lost_at > 0.3:
                self.view.close_chooser()
                self._show(token, fresh=False)
                return
            self._hide()
        else:
            # A tray click that hides the panel must not immediately re-show it.
            if time.monotonic() - self._hidden_at < 0.3:
                return
            self._show(token, fresh=True)
