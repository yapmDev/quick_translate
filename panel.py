import gi
gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
from gi.repository import Adw, Gtk, Gdk, GLib
from pathlib import Path
import time
import clipboard as clipboard_mod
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
        # Whether the next time the window gets the focus is an opening (or a
        # summon), which then reads the clipboard: only a focused window is
        # told what is in it (clipboard.py). None when nothing is waiting.
        self._prefill_pending: bool | None = None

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
            return
        if self._prefill_pending is not None:
            clear_if_stale, self._prefill_pending = self._prefill_pending, None
            clipboard_mod.request_fresh_text(
                lambda text: self._on_fresh_clipboard(text, clear_if_stale))

    def _hide(self):
        # Every hide path goes through here, so it is the only place audio has
        # to be silenced: a panel that is gone must not still be talking.
        self.view.stop_audio()
        # Opening the panel is about a translation: it comes back on that page.
        self.view.close_chooser()
        self._hidden_at = time.monotonic()
        self._prefill_pending = None
        self.set_visible(False)

    def _on_fresh_clipboard(self, text: str, clear_if_stale: bool):
        # The answer comes from another process, so by now the panel may be
        # gone again or the user may already be typing that very text.
        if not self.get_visible():
            return
        if text and text == self.view.get_source_text():
            self.view.collapse_source()
            return
        # Hiding the panel does not empty it, so an opening with nothing new to
        # paste would otherwise come up showing the previous session — which
        # reads as a stale copy being pasted. Opening it means "translate what I
        # just copied", so no new copy means a clean panel. Only on an opening,
        # though: re-summoning a panel that is already up must not wipe what
        # the user is in the middle of typing.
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

    def _show(self, token: str | None, clear_if_stale: bool | None):
        """Map the panel and, once it has the focus, read the clipboard —
        unless `clear_if_stale` is None: a raise, which leaves the boxes be.

        A window that is already up can't take the focus back on Wayland
        without a token the compositor issued for a user action — but a window
        being mapped gets it. So raising a panel that is up but buried goes
        through an unmap first, which keeps everything in it."""
        if self.get_visible():
            self.set_visible(False)
        self._apply_size()
        if token:
            self.set_startup_id(token)
        self._prefill_pending = clear_if_stale
        self.present()
        GLib.idle_add(self._take_focus)

    def _take_focus(self):
        self.view.take_focus()
        return False

    def summon(self, token: str | None = None):
        """Hotkey entry point: always come up, never toggle off.

        Re-triggering it re-reads the clipboard rather than hiding the panel —
        the hotkey is pressed right after copying something, so the intent is
        always "translate this", never "go away".
        """
        if self.get_visible():
            # "Translate this" is about the translation page.
            self.view.close_chooser()
            self._show(token, clear_if_stale=False)
            return
        self._show(token, clear_if_stale=True)

    def toggle(self, token: str | None = None):
        if self.get_visible():
            # Without keep-above the panel stays visible but buried behind
            # whatever window took the focus, which reads as "hidden" — in that
            # case the toggle must raise it, not hide it. The focus-out caused
            # by the tray click itself lands a few ms before this call, so a
            # very recent focus loss still counts as "was on top". Raising is
            # not opening, so it does not touch what is already in the boxes.
            if not self.is_active() and time.monotonic() - self._focus_lost_at > 0.3:
                self._show(token, clear_if_stale=None)
                return
            self._hide()
        else:
            # A tray click that hides the panel must not immediately re-show it.
            if time.monotonic() - self._hidden_at < 0.3:
                return
            self._show(token, clear_if_stale=True)
