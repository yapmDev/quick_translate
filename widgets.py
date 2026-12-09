import gi
gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gtk, Gdk, GLib, Pango
import html
import re
import threading
import prefs
import translate as translate_mod
import tts
from design import add_classes
from language_chooser import LanguageChooser

# Typing keeps firing "changed"; a translation is a network round trip, so the
# request only goes out once the user pauses. Long enough that a pause *inside*
# a sentence does not spend a request: Google's abuse system throttles this
# endpoint, and every keystroke gap under the threshold is one more request
# against whatever budget it is keeping.
DEBOUNCE_MS = 800

# Row 0 of the source selector, and where it starts: Google detects the
# language. What it detected is appended to the row once there is an answer, so
# a misdetection is visible right where it is corrected.
AUTO_LABEL = "Auto"
# Longest language name is 21 characters, and the auto row carries one on top
# of its own word; past this a name ellipsizes instead of widening the header.
LANG_WIDTH_CHARS = 21
# Between the source and target selectors: the direction, read left to right.
# An icon rather than "→" in the caption size, which was too faint to read as
# the thing that ties the two together; the theme's symbolic arrow, at the size
# of the buttons' icons on the same row.
DIRECTION_ICON = "go-next-symbolic"
# The selectors only offer the languages the user keeps (see prefs.py). The
# last row is the way out of that short list: it is not a language, it opens the
# full one — hence an id no language code can collide with.
# Every action has a Ctrl+<key> shortcut, in the panel only (the window's key
# handler — nothing is registered with the desktop). The keys are ones the text
# boxes don't use, so taking them costs nothing: Ctrl+Backspace (delete a word)
# stays theirs, which is why clearing is Ctrl+L. Ctrl+C is shared — see
# handle_shortcut.
SHORTCUT_MODS = Gdk.ModifierType.CONTROL_MASK

# Gap between the panel's floating rows, from base.css's spacing set.
ROW_GAP = 8

# What the source box folds down to while the focus is elsewhere: the answer is
# what the panel is opened to read, so a long text gives its height to the
# translation instead of making it scroll. Taking the focus back unfolds it.
COLLAPSED_LINES = 2

# How long the copy button shows its check after a copy: long enough to be seen
# from the corner of the eye, short enough to be back before the next one.
COPIED_FEEDBACK_MS = 1200
COPY_ICON = "edit-copy-symbolic"
COPIED_ICON = "object-select-symbolic"
COPY_TOOLTIP = "Copy translation (Ctrl+C)"

# What an empty source box says. GTK3's text view has no placeholder of its
# own, so this is a label laid over it (see _build_ui).
SOURCE_PLACEHOLDER = "Type or paste text to translate"

# How long a translation may take before the header shows it is on its way.
# Most answers (all cached ones) land well inside this: a spinner that flashed
# for every one of them would be noise, not news.
BUSY_DELAY_MS = 300

SHOW_ALL = "__show_all__"
SHOW_ALL_LABEL = "Show all…"
# The full language list's height, or the panel's cap if that is lower.
CHOOSER_HEIGHT = 420

# The dictionary card's tabs, in the order they are offered: (stack name,
# title). Only the ones the answer has something for are there at all.
DETAIL_TABS = (
    ("dictionary", "Translations"),
    ("definitions", "Definitions"),
    ("examples", "Examples"),
)
# A dictionary translation's frequency (1-3, see translate._frequency). The
# translations of a part of speech are listed under these, most common first.
FREQUENCY_NAMES = {3: "Common", 2: "Uncommon", 1: "Rare"}

# Google marks the word in an example, and the corrected words in a spelling
# suggestion, with <b>/<i>. Those two tags become Pango's; everything else in
# the string is text, escaped.
_HTML_TAG = re.compile(r"(</?[bi]>)")


def _html_markup(text: str) -> str:
    """Google's tagged HTML as Pango markup, or as plain escaped text if the
    tags don't make well-formed markup (a label given bad markup shows nothing)."""
    parts = _HTML_TAG.split(text)
    markup = "".join(
        part if _HTML_TAG.fullmatch(part) else GLib.markup_escape_text(html.unescape(part))
        for part in parts)
    try:
        Pango.parse_markup(markup, -1, "\0")
    except GLib.Error:
        plain = "".join(p for p in parts if not _HTML_TAG.fullmatch(p))
        return GLib.markup_escape_text(html.unescape(plain))
    return markup


def _wrap_label(text: str = "", *classes: str, markup: bool = False) -> Gtk.Label:
    """A left-aligned label that wraps to whatever width it is given.

    max_width_chars(1): a wrapping label's natural width is its whole text on
    one line, and the panel is as wide as its content asks — left alone, one
    long definition would stretch it across the monitor."""
    label = Gtk.Label(xalign=0, yalign=0)
    label.set_line_wrap(True)
    label.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)
    label.set_max_width_chars(1)
    label.set_hexpand(True)
    if markup:
        label.set_markup(text)
    else:
        label.set_text(text)
    add_classes(label, *classes)
    return label


class _FitScroll(Gtk.ScrolledWindow):
    """A scrolled window that asks for as much height as its content needs
    *at the width it is given*, up to whatever the panel has left.

    GTK3's propagate_natural_height asks the child for its height regardless
    of width — and for wrapping labels (see _wrap_label) that is their height
    at their narrowest, one character a line: a dictionary page that needs
    82px at the panel's width asked for 272, one that needs 154 for 1140, and
    the difference was blank space under the content. A text view sizes
    itself to its own last layout instead, which is why the source box, a
    bare text view, doesn't need this."""

    def __init__(self):
        super().__init__()
        self.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.set_propagate_natural_height(True)

    def do_get_request_mode(self):
        # A scrolled window reports a constant size, and GTK then never asks it
        # for a height at a given width at all — the override below would be
        # dead code without this.
        return Gtk.SizeRequestMode.HEIGHT_FOR_WIDTH

    def do_get_preferred_height_for_width(self, width):
        minimum, natural = Gtk.ScrolledWindow.do_get_preferred_height_for_width(self, width)
        child = self.get_child()
        # A child that can't scroll itself is wrapped in a viewport, and the
        # viewport has the same flaw: it answers with its child's height at
        # any width. Its child is asked instead (the viewport adds nothing to
        # the size: no border, no padding — ds-transparent).
        if isinstance(child, Gtk.Viewport):
            child = child.get_child()
        if child is not None and child.get_visible():
            # No horizontal scrolling, and GNOME's scrollbars overlay the
            # content: the child gets the whole width.
            natural = child.get_preferred_height_for_width(width)[1]
        return minimum, max(minimum, natural)


class _WrapBox(Gtk.FlowBox):
    """A flow box that asks for no more width than its widest child.

    A flow box's natural width is as many children as fit on a line, side by
    side — the same trap as a wrapping label's (see _wrap_label): the panel
    would widen to hold every chip on one row instead of wrapping them."""

    def do_get_preferred_width(self):
        minimum, _natural = Gtk.FlowBox.do_get_preferred_width(self)
        return minimum, minimum


class TranslateView(Gtk.Box):
    """Source box and translation box — the whole app, really."""

    def __init__(self):
        # Two cards with a gap between them, set on the window's ground.
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=ROW_GAP)
        self.set_name("translate-view")
        # The target the panel was last left on, and the short list of
        # languages its selector offers — both from the last run. There is no
        # source to remember: it is always "auto".
        self._target, self._favorites = prefs.load()
        # The source language: "auto" unless the user corrected a detection by
        # hand. A correction is about the text in the box, not a setting — it
        # is not saved, and new text (reset_source) puts the panel back on auto.
        self._source = translate_mod.AUTO
        # The language the last answer was detected as, shown on the auto row.
        self._detected: str | None = None
        # Raised while the selectors are moved from code: they fire "changed"
        # either way, and their handlers translate.
        self._syncing = False
        # The full language list while it is open (see _open_chooser), and how
        # the panel puts it in its own place — set by TranslatorPanel.
        self._chooser = None
        self.show_languages = None
        self._debounce_timeout: int | None = None
        # Responses arrive out of order (a short text typed after a long one can
        # come back first), so every result carries the id of the request that
        # asked for it and anything but the newest is dropped.
        self._request_id = 0
        # The same rule for the audio of a translation: the text can change
        # while its MP3 is still downloading.
        self._speech_id = 0
        # Whether status_label is showing an error: one keeps the translation
        # card up even with no translation in it, since that is where it reads.
        self._status_error = False
        # A translation is out and its spinner is (or is about to be) up — see
        # _set_busy. The timer is the delay before it shows.
        self._busy_timeout: int | None = None
        # The audio for the translation is downloading: the speak button spins
        # instead of showing its icon, and a click cancels.
        self._speech_pending = False
        # The most height the view may ask for (set_max_height). Past it the
        # text boxes scroll instead of making the panel taller.
        self._max_height: int | None = None
        # The timer that puts the copy button back after its check (_show_copied).
        self._copied_timeout: int | None = None
        # The once-a-second tick that counts a rate-limit block down in the
        # status label and retries when it is over (_start_countdown).
        self._countdown_timeout: int | None = None
        # Everything the last answer said besides the translation, and what it
        # offered as translations: its own first, then its alternatives — the
        # chips under the text are these minus the one on screen.
        self._extras: dict = {}
        self._options: list[str] = []
        # The source text the spelling suggestion is for (_on_correction).
        self._correction = ""
        # The dictionary tab last chosen by hand, kept across answers so that
        # looking words up one after another stays on the same view.
        self._details_tab: str | None = None
        self._filling_details = False

        self._build_ui()

    def set_max_height(self, height: int):
        """Cap the height the view asks for: up to it the panel is exactly as
        tall as its content, past it the text boxes scroll."""
        self._max_height = height
        self.queue_resize()

    # A box that is handed less than its natural height shares the shortfall
    # out starting from the child furthest above its minimum — so a short text
    # box keeps its full height and the long one is the one that scrolls.
    def do_get_preferred_height(self):
        minimum, natural = Gtk.Box.do_get_preferred_height(self)
        return minimum, self._capped(minimum, natural)

    def do_get_preferred_height_for_width(self, width):
        minimum, natural = Gtk.Box.do_get_preferred_height_for_width(self, width)
        return minimum, self._capped(minimum, natural)

    def _capped(self, minimum: int, natural: int) -> int:
        if self._max_height is None:
            return natural
        return max(minimum, min(natural, self._max_height))

    def _build_ui(self):
        # Its tooltip says which state it is in (_reload_lang_model).
        self.combo_source, self._source_store = self._build_lang_combo("")
        self.combo_target, self._target_store = self._build_lang_combo(
            "Language of the translation")
        self._reload_lang_model()
        self.combo_source.connect("changed", self._on_source_lang_changed)
        self.combo_target.connect("changed", self._on_target_lang_changed)

        # The direction actually used, read left to right at the top of the
        # translation: the source ("Auto · Portuguese" until corrected), an
        # arrow, the target.
        self._direction_arrow = Gtk.Image.new_from_icon_name(
            DIRECTION_ICON, Gtk.IconSize.SMALL_TOOLBAR)
        # Icons are secondary in the design system; a symbolic icon takes its
        # colour from the CSS one.
        add_classes(self._direction_arrow, "ds-text-secondary")
        header = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
        header.set_name("target-header")
        header.pack_start(self.combo_source, False, False, 0)
        header.pack_start(self._direction_arrow, False, False, 0)
        header.pack_start(self.combo_target, False, False, 0)

        # A translation on its way: a spinner after the selector, not a line of
        # text — the answer being replaced stays readable, whole, until the new
        # one lands (_set_busy).
        self._busy_spinner = Gtk.Spinner()
        self._busy_spinner.set_tooltip_text("Translating…")
        self._busy_spinner.set_valign(Gtk.Align.CENTER)
        self._busy_spinner.set_no_show_all(True)
        header.pack_start(self._busy_spinner, False, False, 0)

        # What went wrong, when something did: an error, or the countdown of a
        # rate-limit block. In the room between the selector and the actions —
        # floated over the text, as it used to be, it covered a one-line
        # translation whole. Shown only while it has something to say
        # (_set_status).
        self.status_label = Gtk.Label(label="", xalign=0)
        self.status_label.set_name("status-label")
        add_classes(self.status_label, "ds-caption", "ds-text-muted")
        self.status_label.set_ellipsize(Pango.EllipsizeMode.END)
        # An ellipsizing label asks for its whole text as its natural width,
        # and the panel is as wide as its content asks: a long error would
        # widen it. It gets whatever the header has left instead (expand).
        self.status_label.set_max_width_chars(1)
        self.status_label.set_no_show_all(True)
        header.pack_start(self.status_label, True, True, 0)

        self.btn_clear = Gtk.Button()
        add_classes(self.btn_clear, "ds-button", "ds-button-icon")
        self.btn_clear.add(Gtk.Image.new_from_icon_name(
            "edit-clear-all-symbolic", Gtk.IconSize.SMALL_TOOLBAR))
        self.btn_clear.set_tooltip_text("Clear (Ctrl+L)")
        self.btn_clear.connect("clicked", self._on_clear)

        # Play/stop in one button: there is one translation on screen, so there
        # is never a second sound to choose between.
        self.btn_speak = Gtk.Button()
        add_classes(self.btn_speak, "ds-button", "ds-button-icon")
        self._speak_icon = Gtk.Image.new_from_icon_name(
            "audio-volume-high-symbolic", Gtk.IconSize.SMALL_TOOLBAR)
        # While the audio downloads the button spins in place of its icon: the
        # wait is the button's, so that is where it shows (_sync_speak_button).
        self._speak_spinner = Gtk.Spinner()
        self._speak_face = Gtk.Stack()
        self._speak_face.add_named(self._speak_icon, "icon")
        self._speak_face.add_named(self._speak_spinner, "loading")
        self._speak_face.show_all()
        self.btn_speak.add(self._speak_face)
        self.btn_speak.connect("clicked", self._on_speak)

        self.btn_copy = Gtk.Button()
        add_classes(self.btn_copy, "ds-button", "ds-button-icon")
        self._copy_icon = Gtk.Image.new_from_icon_name(
            COPY_ICON, Gtk.IconSize.SMALL_TOOLBAR)
        self.btn_copy.add(self._copy_icon)
        self.btn_copy.set_tooltip_text(COPY_TOOLTIP)
        self.btn_copy.connect("clicked", self._on_copy)

        # Every action here is conditional (see _update_actions), so none of
        # them may be turned on by the panel's show_all: their visibility is
        # decided by the state of the boxes, not by the window coming up.
        # show_all stops at a no-show-all widget instead of descending into it,
        # so the icon inside each button has to be shown by hand — otherwise the
        # button comes up empty the moment _update_actions reveals it.
        for button in (self.btn_clear, self.btn_speak, self.btn_copy):
            button.set_no_show_all(True)
            button.get_child().show()
        # Ctrl+<key> → the button it presses (handle_shortcut). Each one is
        # written into its button's tooltip too, which is where it is found.
        self._shortcuts = {
            Gdk.KEY_l: self.btn_clear,
            Gdk.KEY_p: self.btn_speak,
            Gdk.KEY_c: self.btn_copy,
        }

        # Clear floats over the source's bottom-right corner, only while the
        # pointer is on that box (_hover_card): it takes no height of its own.
        source_actions = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
        source_actions.pack_end(self.btn_clear, False, False, 0)

        # Listen and copy sit at the far end of the translation's header, the
        # row the language already takes: there they cover none of the text,
        # and are on screen whenever they would do something. pack_end stacks
        # right to left, so copy takes the very end.
        header.pack_end(self.btn_copy, False, False, 0)
        header.pack_end(self.btn_speak, False, False, 0)

        source_scroll = Gtk.ScrolledWindow()
        add_classes(source_scroll, "ds-transparent")
        source_scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        # The box asks for as much height as its text needs, which is what lets
        # the panel be only as tall as its content (up to the cap in geometry.py,
        # past which the box scrolls instead).
        source_scroll.set_propagate_natural_height(True)
        self.source_view = Gtk.TextView()
        self.source_view.set_name("source-text")
        add_classes(self.source_view, "ds-text-view")
        self.source_view.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
        self.source_view.get_buffer().connect("changed", self._on_source_changed)
        source_scroll.add(self.source_view)
        self.source_view.connect("size-allocate", self._on_text_view_allocated)

        # The folded source: the same text, cut at COLLAPSED_LINES with an
        # ellipsis. Not editable — a click, or Tab landing on it, unfolds the
        # box with the focus in it (_on_set_focus). Focusable for that reason
        # only: the text view is unreachable by keyboard while it is folded.
        self._source_preview = Gtk.Label(xalign=0, yalign=0)
        self._source_preview.set_name("source-preview")
        self._source_preview.set_line_wrap(True)
        self._source_preview.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)
        self._source_preview.set_lines(COLLAPSED_LINES)
        self._source_preview.set_ellipsize(Pango.EllipsizeMode.END)
        # A wrapping label asks for its whole text on one line as its natural
        # width, and the panel is as wide as its content asks: left alone it
        # would stretch the window across the monitor. One character asked for,
        # and it wraps to whatever width the card hands it.
        self._source_preview.set_max_width_chars(1)
        self._preview_box = Gtk.EventBox()
        self._preview_box.set_can_focus(True)
        self._preview_box.set_tooltip_text("Click to edit")
        self._preview_box.add(self._source_preview)
        self._preview_box.connect("button-press-event", lambda *_: self._expand_source())

        # Not homogeneous: the card is as tall as whichever of the two is up.
        self._source_stack = Gtk.Stack()
        self._source_stack.set_vhomogeneous(False)
        self._source_stack.set_hhomogeneous(False)
        # The placeholder: a muted label over the empty box, at the spot the
        # first line of text will take. Pass-through, so a click on it lands
        # in the text view underneath; shown only while the buffer is empty
        # (_on_source_changed), hence no-show-all against the panel's show_all.
        self._placeholder = Gtk.Label(label=SOURCE_PLACEHOLDER, xalign=0)
        self._placeholder.set_name("source-placeholder")
        add_classes(self._placeholder, "ds-text-muted")
        self._placeholder.set_ellipsize(Pango.EllipsizeMode.END)
        self._placeholder.set_halign(Gtk.Align.FILL)
        self._placeholder.set_valign(Gtk.Align.START)
        source_edit = Gtk.Overlay()
        source_edit.add(source_scroll)
        source_edit.add_overlay(self._placeholder)
        source_edit.set_overlay_pass_through(self._placeholder, True)
        self._placeholder.set_no_show_all(True)

        self._source_stack.add_named(source_edit, "edit")
        self._source_stack.add_named(self._preview_box, "folded")
        # Both children stay visible: a stack only switches between visible
        # ones, and draws and sizes just the current one.
        source_edit.show_all()
        self._preview_box.show_all()
        self._source_stack.set_visible_child_name("edit")

        # Under the source, from the answer: how it reads in Latin script, and
        # what Google thinks was meant to be typed. Outside the stack, so the
        # folded source keeps them too.
        self._source_translit = _wrap_label("", "ds-caption", "ds-text-muted")
        self._source_translit.set_lines(COLLAPSED_LINES)
        self._source_translit.set_ellipsize(Pango.EllipsizeMode.END)
        correction_hint = Gtk.Label(label="Did you mean")
        add_classes(correction_hint, "ds-caption", "ds-text-muted")
        self._correction_button = Gtk.Button()
        add_classes(self._correction_button,
                    "ds-button-bare", "ds-text-accent", "ds-caption")
        self._correction_button.set_tooltip_text("Translate this instead")
        correction_text = Gtk.Label(xalign=0)
        correction_text.set_ellipsize(Pango.EllipsizeMode.END)
        self._correction_button.add(correction_text)
        self._correction_button.connect("clicked", self._on_correction)
        self._correction_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
        self._correction_row.pack_start(correction_hint, False, False, 0)
        self._correction_row.pack_start(self._correction_button, False, False, 0)
        self._correction_row.show_all()
        self._source_extra = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        self._source_extra.set_name("source-extra")
        self._source_extra.pack_start(self._source_translit, False, False, 0)
        self._source_extra.pack_start(self._correction_row, False, False, 0)
        # Each of them, and the row as a whole (it has padding even empty), is
        # up only while the answer has something for it (_show_extras).
        for widget in (self._source_translit, self._correction_row, self._source_extra):
            widget.set_no_show_all(True)
        source_body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        source_body.pack_start(self._source_stack, True, True, 0)
        source_body.pack_start(self._source_extra, False, False, 0)

        # Its content is a box with a wrapping label (the romanization), not
        # a bare text view: see _FitScroll.
        target_scroll = _FitScroll()
        add_classes(target_scroll, "ds-transparent")
        self.target_view = Gtk.TextView()
        self.target_view.set_name("target-text")
        add_classes(self.target_view, "ds-text-view")
        self.target_view.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
        self.target_view.set_editable(False)
        self.target_view.set_cursor_visible(False)
        # The romanization scrolls with the text it spells out: it is as long
        # as the translation. Never pasted into, the translation box doesn't
        # need _on_text_view_allocated — and it no longer owns the scroll.
        self._target_translit = _wrap_label("", "ds-caption", "ds-text-muted")
        self._target_translit.set_name("target-translit")
        self._target_translit.set_no_show_all(True)
        target_content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        target_content.pack_start(self.target_view, True, True, 0)
        target_content.pack_start(self._target_translit, False, False, 0)
        target_scroll.add(target_content)

        # Other ways to say the whole text, as chips: one click and it is the
        # translation — the one copied, the one read out (_use_alternative).
        self._alternatives = _WrapBox()
        self._alternatives.set_name("target-alternatives")
        add_classes(self._alternatives, "ds-chips")
        self._alternatives.set_selection_mode(Gtk.SelectionMode.NONE)
        self._alternatives.set_homogeneous(False)
        self._alternatives.set_row_spacing(4)
        self._alternatives.set_column_spacing(4)
        self._alternatives.set_max_children_per_line(100)
        self._alternatives.set_no_show_all(True)

        # The header sits above the text, inside the card: the language belongs
        # to the translation, so that is where it is chosen.
        target_body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        target_body.pack_start(header, False, False, 0)
        target_body.pack_start(target_scroll, True, True, 0)
        target_body.pack_start(self._alternatives, False, False, 0)

        # Source on top, translation underneath, each on its own card and each
        # as tall as its text: the panel grows with what it holds instead of
        # splitting a fixed height. Should the two together outgrow the cap,
        # the box shares the shortfall out and both scroll.
        source_card = self._hover_card(source_body, source_actions)
        # The status label is in the header, above the text it is about.
        # for good: an error must be seen without going looking.
        self.target_card = self._hover_card(
            target_body, None)
        # Shown only when there is something to show (_update_actions), so the
        # panel's show_all must not turn it on. Its own contents are shown now,
        # before the flag goes up — show_all stops at a no-show-all widget.
        self.target_card.show_all()
        self.target_card.set_no_show_all(True)

        self.details_card = self._build_details_card()

        self.pack_start(source_card, True, True, 0)
        self.pack_start(self.target_card, True, True, 0)
        self.pack_start(self.details_card, True, True, 0)

        self._placeholder.set_visible(not self.get_source_text())
        # Reads both boxes, so it waits until they exist.
        self._sync_speak_button()
        self._update_actions()

    def _on_text_view_allocated(self, view, allocation):
        # GTK3 text view bug: a paste scrolls to the cursor while the box is
        # still its old height, and when the box then grows to fit (the panel is
        # as tall as its content) the view takes the new size but leaves its
        # scroll adjustment at the old page size — the text stays scrolled down,
        # first lines cut off and blank space under the last one, with nothing
        # left to scroll. Allocating the view again puts the two back in step.
        # It can't be queued from inside an allocation, hence the idle.
        page = view.get_vadjustment().get_page_size()
        if page and page != allocation.height:
            GLib.idle_add(self._reallocate, view)

    @staticmethod
    def _reallocate(view):
        view.queue_allocate()
        return False

    def handle_shortcut(self, event) -> bool:
        """Press the button an action shortcut stands for. True if `event` was
        one, whether or not it did anything.

        A shortcut is the same action as its button and goes through the button
        itself, so it is available exactly when the button would be shown
        (_update_actions) — hidden under the hover or not. One whose button is
        absent does nothing, but is still consumed: it must not fall through to
        the text box as some other key.

        Ctrl+C is the exception: with text selected in the focused box it is
        that box's own copy, and only otherwise copies the translation.
        """
        mods = event.state & Gtk.accelerator_get_default_mod_mask()
        if mods != SHORTCUT_MODS:
            return False
        keyval = Gdk.keyval_to_lower(event.keyval)
        button = self._shortcuts.get(keyval)
        if button is None:
            return False
        if keyval == Gdk.KEY_c:
            focus = self.get_toplevel().get_focus()
            if isinstance(focus, Gtk.TextView) and focus.get_buffer().get_has_selection():
                return False
        if button.get_visible():
            button.clicked()
        return True

    def _hover_card(self, content, actions) -> Gtk.Widget:
        """A card holding `content`, with `actions` (if any) floating over its
        bottom-right corner while the pointer is on it."""
        overlay = Gtk.Overlay()
        overlay.add(content)

        card = add_classes(Gtk.EventBox(), "ds-view", "ds-float")
        card.set_above_child(False)
        card.add(overlay)

        if actions is None:
            return card

        actions.set_name("card-actions")
        actions.set_halign(Gtk.Align.END)
        actions.set_valign(Gtk.Align.END)
        # A revealer rather than plain visibility: _update_actions owns each
        # button's visibility, the hover only decides whether the row as a
        # whole is up — and a fade reads as the box offering, not as a jump.
        revealer = Gtk.Revealer()
        revealer.set_transition_type(Gtk.RevealerTransitionType.CROSSFADE)
        revealer.set_halign(Gtk.Align.END)
        revealer.set_valign(Gtk.Align.END)
        revealer.add(actions)
        overlay.add_overlay(revealer)

        card.add_events(Gdk.EventMask.ENTER_NOTIFY_MASK | Gdk.EventMask.LEAVE_NOTIFY_MASK)
        card.connect("enter-notify-event", lambda *_: revealer.set_reveal_child(True))
        card.connect("leave-notify-event", self._on_card_leave, revealer)
        return card

    def _on_card_leave(self, _card, event, revealer):
        # Moving onto the text view or a button inside the card is a "leave"
        # too (into a child window): only a real exit puts the actions away.
        if event.detail != Gdk.NotifyType.INFERIOR:
            revealer.set_reveal_child(False)
        return False

    def _build_details_card(self) -> Gtk.Widget:
        """The dictionary: what the answer says about the word itself, a tab
        per kind (DETAIL_TABS), under the translation. It only comes with words
        and short expressions — for a sentence Google sends none of it, and the
        card is not there (_update_actions)."""
        self._details_stack = Gtk.Stack()
        self._details_stack.set_vhomogeneous(False)
        self._details_stack.set_hhomogeneous(False)
        self._details_stack.connect("notify::visible-child-name", self._on_details_tab)

        switcher = Gtk.StackSwitcher()
        switcher.set_stack(self._details_stack)
        switcher.get_style_context().remove_class("linked")
        add_classes(switcher, "ds-tabs", "ds-caption")
        switcher.set_halign(Gtk.Align.START)
        header = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
        header.set_name("details-header")
        header.pack_start(switcher, False, False, 0)

        # As tall as the page on show, up to what the panel has left: the
        # longest of the three cards is the one that scrolls (see _capped), and
        # with a single word that is this one.
        self._details_scroll = _FitScroll()
        add_classes(self._details_scroll, "ds-transparent")
        self._details_scroll.add(self._details_stack)

        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        body.pack_start(header, False, False, 0)
        body.pack_start(self._details_scroll, True, True, 0)
        card = self._hover_card(body, None)
        card.show_all()
        card.set_no_show_all(True)
        return card

    def _build_lang_combo(self, tooltip: str):
        """An empty selector over (code, name) rows, filled by _fill_store: the
        rows change as the short list does, so the model is kept around."""
        store = Gtk.ListStore(str, str)

        combo = Gtk.ComboBox.new_with_model(store)
        add_classes(combo, "ds-combo", "ds-caption")
        combo.set_tooltip_text(tooltip)
        # Column 0 is the language code, so the selection is read and written as
        # a code (set_active_id/get_active_id) instead of as a row index. The
        # popup is a plain column: it only ever holds the short list, and the
        # hundred-language grid it used to need moved to the chooser dialog.
        combo.set_id_column(0)

        renderer = Gtk.CellRendererText(
            ellipsize=Pango.EllipsizeMode.END, max_width_chars=LANG_WIDTH_CHARS)
        combo.pack_start(renderer, True)
        combo.add_attribute(renderer, "text", 1)
        # Sized to its language, not stretched across the header.
        combo.set_halign(Gtk.Align.START)
        combo.set_valign(Gtk.Align.CENTER)
        return combo, store

    def _visible_languages(self, current: str) -> list[tuple[str, str]]:
        """What the selector shows without being asked for the full list: the
        favourites, plus whatever it is currently set to — unstarring the
        selected language must not leave the selector unable to show it.
        In LANGUAGES order, so starring never shuffles the rows around."""
        keep = set(self._favorites) | {current}
        return [entry for entry in translate_mod.LANGUAGES if entry[0] in keep]

    def _auto_label(self) -> str:
        if self._detected:
            return f"{AUTO_LABEL} · {translate_mod.language_name(self._detected)}"
        return AUTO_LABEL

    def _reload_lang_model(self):
        """Rebuild both short lists and put the selections back on them."""
        self._syncing = True
        for store, combo, current, auto_row in (
                (self._source_store, self.combo_source, self._source, True),
                (self._target_store, self.combo_target, self._target, False)):
            store.clear()
            if auto_row:
                # Always row 0: _set_detected relabels it in place.
                store.append([translate_mod.AUTO, self._auto_label()])
            for code, name in self._visible_languages(current):
                store.append([code, name])
            store.append([SHOW_ALL, SHOW_ALL_LABEL])
            combo.set_active_id(current)
        self._syncing = False
        # What the selector is doing, not a claim that the detection is wrong:
        # most of the time it isn't.
        self.combo_source.set_tooltip_text(
            "Language of the original text, detected automatically. "
            "Pick one to set it by hand"
            if self._source == translate_mod.AUTO else
            "Language of the original text, set by hand. Auto detects it again")

    # ---- public API -------------------------------------------------

    def reset_source(self):
        """Back to detecting the source: a language picked by hand corrected
        the text that was in the box, and says nothing about the next one."""
        if self._source != translate_mod.AUTO:
            self._source = translate_mod.AUTO
            self._reload_lang_model()

    def set_source_text(self, text: str):
        buf = self.source_view.get_buffer()
        buf.set_text(text)
        buf.place_cursor(buf.get_end_iter())

    def get_source_text(self) -> str:
        buf = self.source_view.get_buffer()
        return buf.get_text(buf.get_start_iter(), buf.get_end_iter(), False)

    def get_translation(self) -> str:
        buf = self.target_view.get_buffer()
        return buf.get_text(buf.get_start_iter(), buf.get_end_iter(), False)

    def copy_translation(self) -> bool:
        text = self.get_translation()
        if not text:
            return False
        Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD).set_text(text, -1)
        return True

    def focus_source(self):
        self._expand_source()

    def take_focus(self):
        """Put the focus where the panel left it: in the source box, unless the
        box is folded — raising the panel must not unfold it."""
        if self._chooser is not None:
            self._chooser.focus_search()
            return
        if self._source_stack.get_visible_child_name() == "edit":
            self.source_view.grab_focus()

    def collapse_source(self):
        """Fold the source box and take the focus out of it — for a panel that
        was opened to read the answer to a text it brought in itself."""
        # Focus first, fold second: a stack that switches away from the child
        # holding the focus hands it to the new one — here the folded text,
        # which would take that as Tab landing on it and unfold right away.
        window = self.get_toplevel()
        if isinstance(window, Gtk.Window):
            window.set_focus(None)
        self._collapse_source()

    # ---- folding the source -----------------------------------------

    def do_hierarchy_changed(self, previous):
        # The focus is the window's, and only the window says where it moved:
        # a text view's own focus-out also fires when the whole panel loses
        # focus to another app, which must leave the box as it was.
        window = self.get_toplevel()
        if window is not previous and isinstance(window, Gtk.Window):
            window.connect_after("set-focus", self._on_set_focus)

    def _on_set_focus(self, _window, widget):
        if widget is self._preview_box:
            # Tab landed on the folded text: that is asking to edit it. Not
            # from inside the focus change itself, which is still under way.
            GLib.idle_add(self._expand_source)
        elif widget is not None and widget is not self.source_view:
            self._collapse_source()

    def _collapse_source(self):
        # An empty box has nothing to fold, and folded it would be a blank
        # line the user has to click before typing.
        if self.get_source_text().strip():
            self._source_stack.set_visible_child_name("folded")

    def _expand_source(self):
        self._source_stack.set_visible_child_name("edit")
        self.source_view.grab_focus()
        return False

    def _update_preview(self):
        # A summary, not the text: line breaks would spend the two lines on
        # blank space, so every run of whitespace reads as one space.
        text = " ".join(self.get_source_text().split())
        self._source_preview.set_text(text)
        if not text:
            self._source_stack.set_visible_child_name("edit")

    def translate_now(self):
        self._cancel_pending()
        self._run_translation()

    # ---- translation flow -------------------------------------------

    def _on_source_changed(self, _buf):
        # Not debounced: the button follows the text on screen, not the
        # translation the text will eventually ask for.
        self._update_actions()
        self._update_preview()
        self._placeholder.set_visible(not self.get_source_text())
        self._cancel_pending()
        self._debounce_timeout = GLib.timeout_add(DEBOUNCE_MS, self._run_translation)

    def _cancel_pending(self):
        if self._debounce_timeout:
            GLib.source_remove(self._debounce_timeout)
            self._debounce_timeout = None

    def _run_translation(self):
        self._debounce_timeout = None
        text = self.get_source_text()
        # Bumped even for empty input: it invalidates whatever is still in
        # flight, so a late answer can't repopulate a box the user just cleared.
        self._request_id += 1
        request_id = self._request_id

        if not text.strip():
            self._set_busy(False)
            self._set_translation("")
            self._show_extras({})
            self._set_status("")
            # There is nothing left to have detected, nor a text for a hand-
            # picked source to be about. The target stays put: it is a choice
            # made in the selector, not something the box implies.
            self._set_detected(None)
            self.reset_source()
            return False

        self._set_status("")
        self._set_busy(True)
        threading.Thread(
            target=self._worker,
            args=(request_id, text, self._source, self._target),
            daemon=True,
        ).start()
        return False

    def _worker(self, request_id: int, text: str, source: str, target: str):
        try:
            result = translate_mod.translate(text, source=source, target=target)
        except translate_mod.TranslationError as exc:
            GLib.idle_add(self._on_failure, request_id, str(exc))
            return
        GLib.idle_add(self._on_success, request_id, result)

    def _on_success(self, request_id: int, result: dict):
        if request_id != self._request_id:
            return False
        self._set_busy(False)
        # With a source picked by hand, Google just echoes it back: there is
        # no detection to show.
        auto = self._source == translate_mod.AUTO
        self._set_detected(result["source"] if auto else None)

        if auto and result["source"] == self._target:
            # Detection landed on the target itself, so what came back is the
            # input again. "Auto" means "get me out of whatever this is", so the
            # panel turns around and asks for the alternate target — by moving
            # the selector, not by quietly translating somewhere else than what
            # the header says. It can't loop: the new target is not the
            # detected language, so the next answer won't take this branch.
            self._select_target(self._alternate_to(self._target))
            self.translate_now()
            return False

        self._set_translation(result["text"])
        self._show_extras(result)
        self._set_status("")
        return False

    def _on_failure(self, request_id: int, message: str):
        if request_id != self._request_id:
            return False
        self._set_busy(False)
        self._set_status(message, error=True)
        self._start_countdown()
        return False

    def _set_translation(self, text: str):
        self.target_view.get_buffer().set_text(text)
        # The check was about the text that was there: a new one is uncopied.
        if self._copied_timeout:
            GLib.source_remove(self._copied_timeout)
            self._reset_copy_button()
        # Whatever is playing belongs to the text that was there a moment ago,
        # so a new translation silences it: the box and the speakers must not
        # disagree. It also drops any audio still on its way.
        self.stop_audio()
        self._update_actions()

    def _set_status(self, text: str, error: bool = False, countdown: bool = False):
        # Anything else taking the label over — a new request, an answer from
        # the cache, another error — ends the countdown that was on it.
        if not countdown:
            self._stop_countdown()
        self.status_label.set_text(text)
        self.status_label.set_visible(bool(text))
        self._status_error = error and bool(text)
        # Muted and destructive are both colours of the same label: only one of
        # them may be on it at a time.
        style = self.status_label.get_style_context()
        if error:
            style.remove_class("ds-text-muted")
            style.add_class("ds-text-destructive")
        else:
            style.remove_class("ds-text-destructive")
            style.add_class("ds-text-muted")
        self._update_actions()

    def _set_busy(self, busy: bool):
        """Say a translation is on its way — after BUSY_DELAY_MS, so that a
        quick answer never shows a spinner at all — or that it has landed."""
        if self._busy_timeout:
            GLib.source_remove(self._busy_timeout)
            self._busy_timeout = None
        if busy:
            self._busy_timeout = GLib.timeout_add(BUSY_DELAY_MS, self._show_busy)
            return
        self._busy_spinner.stop()
        self._busy_spinner.hide()
        self._update_actions()

    def _show_busy(self):
        self._busy_timeout = None
        self._busy_spinner.start()
        self._busy_spinner.show()
        # The first translation has no card to show it in yet: it comes up
        # with the spinner (_update_actions).
        self._update_actions()
        return False

    # ---- rate limit ----------------------------------------------------

    def _start_countdown(self):
        """If the error just shown is the rate-limit block, keep its number
        live and retry when it runs out.

        Whether an error is the block is asked of the block itself: it is
        shared with speech, so either failure can be the one that armed it.
        The retry is the translation only — a cached one costs nothing — and
        never the audio: a sound starting two minutes after the click would be
        nobody's idea of an answer.
        """
        self._stop_countdown()
        if translate_mod.cooldown_left():
            self._countdown_timeout = GLib.timeout_add(1000, self._countdown_tick)

    def _stop_countdown(self):
        if self._countdown_timeout:
            GLib.source_remove(self._countdown_timeout)
            self._countdown_timeout = None

    def _countdown_tick(self):
        left = translate_mod.cooldown_left()
        if left:
            self._set_status(translate_mod.rate_limit_message(left),
                             error=True, countdown=True)
            return True
        # Over. Dropped before anything touches the label: _set_status would
        # otherwise remove the very source this callback is running in.
        self._countdown_timeout = None
        self._set_status("")
        self.translate_now()
        return False

    # ---- languages ---------------------------------------------------

    def _alternate_to(self, code: str) -> str:
        """Somewhere to translate into that isn't `code`."""
        if code != translate_mod.DEFAULT_TARGET:
            return translate_mod.DEFAULT_TARGET
        return translate_mod.ALTERNATE_TARGET

    def _set_detected(self, code: str | None):
        """Show what Google detected the text as on the source selector's auto
        row — or just "Auto", while there is nothing detected."""
        self._detected = code
        # Relabelling a row in place emits no "changed": nothing to guard.
        self._source_store[0][1] = self._auto_label()

    def _select_source(self, source: str):
        """Correct the source language by hand (or go back to auto).

        Picking the language the panel translates *into* turns the pair
        around, as a swap would — the target becomes the source picked before,
        or the alternate when that was auto (never the detection being
        corrected: that is the language the text is *not* in) — rather than
        asking Google to turn Spanish into Spanish."""
        previous = self._source
        self._source = source
        if source != translate_mod.AUTO:
            if source not in self._favorites:
                self._favorites.append(source)
            if source == self._target:
                # Not _select_target: the target is the panel's doing here, so
                # it must not be starred.
                self._target = (previous if previous not in (translate_mod.AUTO, source)
                                else self._alternate_to(source))
        self._reload_lang_model()
        self._update_actions()
        prefs.save(self._target, self._favorites)

    def _select_target(self, target: str, picked: bool = False):
        """Move the panel to a target language, and remember it.

        `picked` says the user chose it by hand: that, and only that, puts it
        on the short list. The auto pivot is the panel's doing and must not
        star anything; the selector keeps showing its current language
        regardless (_visible_languages). The model is refilled before the
        selection is applied to it — a language that is not in the selector
        yet cannot be selected in it.
        """
        self._target = target
        if picked and target not in self._favorites:
            self._favorites.append(target)
        self._reload_lang_model()
        self._update_actions()
        prefs.save(self._target, self._favorites)

    def _update_actions(self):
        """Show each action only where it would do something.

        A button that is there but does nothing — clear on an empty box, copy
        on an empty translation — is a thing to read and decide about every
        time the panel opens, and a greyed-out one is the same cost without
        even the possibility of a click. The rows are small enough that the
        buttons appearing as they become usable reads as the panel following
        along rather than as things moving around.
        """
        self.btn_clear.set_visible(bool(self.get_source_text()))
        translation = bool(self.get_translation().strip())
        # The translation card itself only exists on screen once there is an
        # answer — a translation, or an error saying why there isn't one.
        self.target_card.set_visible(
            translation or self._status_error or self._busy_spinner.get_visible())
        # The dictionary is about the answer on screen: none, no dictionary.
        self.details_card.set_visible(
            translation and bool(self._details_stack.get_children()))
        self.btn_copy.set_visible(translation)
        # Nothing to read out, or a target language Google has no voice for.
        self.btn_speak.set_visible(translation and tts.has_voice(self._target))

    def _picked(self, combo, apply) -> str | None:
        """The language the user just chose in `combo`, or None if none was.

        The "show all" row is not a language: it puts the selector back where it
        was and hands over to the full chooser, whose answer is given to `apply`
        later, once it closes.
        """
        code = combo.get_active_id()
        if code != SHOW_ALL:
            return code
        self._reload_lang_model()
        # Not from inside this handler: `changed` comes while the combo's popup
        # is still being taken down, in the middle of the event that picked the
        # row. By the idle it is gone.
        GLib.idle_add(self._open_chooser, apply)
        return None

    def _open_chooser(self, apply):
        if self._chooser is not None or self.show_languages is None:
            return False
        self._chooser = LanguageChooser(
            self._favorites, lambda chooser: self._on_chooser_closed(chooser, apply),
            min(self._max_height or CHOOSER_HEIGHT, CHOOSER_HEIGHT))
        self.show_languages(self._chooser)
        return False

    def close_chooser(self):
        """Close the full language list, if it is open, without picking."""
        if self._chooser is not None:
            self._chooser.close()

    def _on_chooser_closed(self, chooser, apply):
        self._chooser = None
        # The chooser stands in the panel's place: taking it out gives the
        # panel back.
        parent = chooser.get_parent()
        if parent is not None:
            parent.remove(chooser)
        self.take_focus()
        if list(chooser.favorites) != self._favorites:
            # Starring stands on its own: it has to be kept even when the
            # chooser was closed without picking a language.
            self._favorites = list(chooser.favorites)
            self._reload_lang_model()
            prefs.save(self._target, self._favorites)
        if chooser.chosen is not None:
            apply(chooser.chosen)

    def _on_target_lang_changed(self, combo):
        if self._syncing:
            return
        code = self._picked(combo, self._apply_target)
        if code is not None:
            self._apply_target(code)

    def _apply_target(self, code: str):
        if code == self._target:
            return
        if code == self._source:
            # The source picked by hand, now asked for as the target: the pair
            # turns around. (With auto, picking the language the text was
            # detected as is settled by the pivot in _on_success instead.)
            self._source = self._target
        self._select_target(code, picked=True)
        self.translate_now()

    def _on_source_lang_changed(self, combo):
        if self._syncing:
            return
        code = self._picked(combo, self._apply_source)
        if code is not None:
            self._apply_source(code)

    def _apply_source(self, code: str):
        if code == self._source:
            return
        self._select_source(code)
        self.translate_now()

    # ---- what comes with the translation ------------------------------

    def _show_extras(self, result: dict):
        """Lay out everything the answer carried besides the translation, or
        clear it all for an empty `result`. Each piece is only on screen while
        it has something in it."""
        self._extras = result
        main = result.get("text", "")
        self._options = [main, *result.get("alternatives", ())] if main else []

        source_translit = result.get("source_translit", "")
        self._source_translit.set_text(source_translit)
        self._source_translit.set_tooltip_text(source_translit or None)
        self._source_translit.set_visible(bool(source_translit))

        self._correction = result.get("correction", "")
        markup = result.get("correction_markup", "")
        self._correction_button.get_child().set_markup(
            _html_markup(markup) if markup else GLib.markup_escape_text(self._correction))
        self._correction_row.set_visible(bool(self._correction))
        self._source_extra.set_visible(bool(source_translit or self._correction))

        self._sync_alternatives()
        self._fill_details(result)
        self._update_actions()

    def _sync_alternatives(self):
        """Chips for every option the answer offered but the one on screen, and
        the romanization only while it is of the text it was sent with."""
        current = self.get_translation()
        for child in self._alternatives.get_children():
            self._alternatives.remove(child)
        for option in self._options:
            if option == current:
                continue
            chip = Gtk.Button(label=option)
            add_classes(chip, "ds-chip", "ds-chip-text")
            chip.set_tooltip_text("Use this translation")
            chip.connect("clicked", lambda _b, text=option: self._use_alternative(text))
            chip.show()
            self._alternatives.add(chip)
            # The flow box's own child wrapper is a focus stop of its own; the
            # chip inside it is the one that does something.
            chip.get_parent().set_can_focus(False)
            chip.get_parent().show()
        self._alternatives.set_visible(bool(self._alternatives.get_children()))

        translit = self._extras.get("target_translit", "")
        own = bool(translit) and bool(self._options) and current == self._options[0]
        self._target_translit.set_text(translit if own else "")
        self._target_translit.set_visible(own)

    def _use_alternative(self, text: str):
        """Make one of the answer's alternatives the translation: the text in
        the box is what is copied and read out, so the choice is made there."""
        self._set_translation(text)
        self._sync_alternatives()

    def _on_correction(self, _btn):
        if self._correction:
            self.set_source_text(self._correction)
            self.translate_now()

    def _on_details_tab(self, stack, _pspec):
        if not self._filling_details and stack.get_visible_child_name():
            self._details_tab = stack.get_visible_child_name()

    def _fill_details(self, result: dict):
        """One page per kind the answer has something for, back on the tab
        last chosen if this answer has it too."""
        self._filling_details = True
        for child in self._details_stack.get_children():
            self._details_stack.remove(child)
        builders = {
            "dictionary": (result.get("dictionary"), self._dictionary_page),
            "definitions": (result.get("definitions"), self._definitions_page),
            "examples": (result.get("examples"), self._examples_page),
        }
        for name, title in DETAIL_TABS:
            data, build = builders[name]
            if data:
                page = build(data)
                page.set_name("details-page")
                page.show_all()
                self._details_stack.add_titled(page, name, title)
        if self._details_tab and self._details_stack.get_child_by_name(self._details_tab):
            self._details_stack.set_visible_child_name(self._details_tab)
        self._details_scroll.get_vadjustment().set_value(0)
        self._filling_details = False

    @staticmethod
    def _part_of_speech(pos: str) -> Gtk.Label:
        label = Gtk.Label(label=pos.capitalize(), xalign=0)
        add_classes(label, "ds-caption", "ds-strong", "ds-text-muted")
        return label

    def _dictionary_page(self, groups) -> Gtk.Widget:
        """The word's translations by part of speech, each with the source words
        it translates back to — sorted into common, uncommon and rare, under a
        heading each."""
        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        for pos, entries in groups:
            group = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
            if pos:
                group.pack_start(self._part_of_speech(pos), False, False, 0)
            # One grid for the whole part of speech, headings included as rows
            # across both columns: the words then line up from one band to the
            # next instead of each band sizing its own column.
            grid = Gtk.Grid(column_spacing=12, row_spacing=4)
            row = 0
            for frequency, name in FREQUENCY_NAMES.items():
                band = [e for e in entries if e[2] == frequency]
                if not band:
                    continue
                heading = Gtk.Label(label=name, xalign=0.5)
                # The accent, not bold: bold muted is the part of speech above,
                # and the band is a level under it.
                add_classes(heading, "ds-caption", "ds-text-accent")
                heading.set_hexpand(True)
                if row:
                    # The gap a band leaves before the next, from the spacing set.
                    heading.set_margin_top(8)
                grid.attach(heading, 0, row, 2, 1)
                row += 1
                for word, reverse, _frequency in band:
                    word_label = Gtk.Label(label=word, xalign=0, yalign=0)
                    word_label.set_line_wrap(True)
                    word_label.set_max_width_chars(LANG_WIDTH_CHARS)
                    grid.attach(word_label, 0, row, 1, 1)
                    grid.attach(_wrap_label(", ".join(reverse), "ds-caption", "ds-text-muted"),
                                1, row, 1, 1)
                    row += 1
            group.pack_start(grid, False, False, 0)
            page.pack_start(group, False, False, 0)
        return page

    def _definitions_page(self, groups) -> Gtk.Widget:
        """Meanings of the source word, numbered, each with an example and a
        few words that say much the same."""
        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        for pos, senses, loose_synonyms in groups:
            group = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
            if pos:
                group.pack_start(self._part_of_speech(pos), False, False, 0)
            for number, (gloss, example, synonyms) in enumerate(senses, start=1):
                sense = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
                index = Gtk.Label(label=f"{number}.", xalign=1, yalign=0)
                add_classes(index, "ds-text-muted")
                sense.pack_start(index, False, False, 0)
                text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
                text.pack_start(_wrap_label(gloss), False, False, 0)
                if example:
                    text.pack_start(_wrap_label(
                        f"“{example}”", "ds-caption", "ds-text-secondary", "ds-quote"),
                        False, False, 0)
                if synonyms:
                    text.pack_start(self._synonyms_label(synonyms), False, False, 0)
                sense.pack_start(text, True, True, 0)
                group.pack_start(sense, False, False, 0)
            for synonyms in loose_synonyms:
                group.pack_start(self._synonyms_label(synonyms), False, False, 0)
            page.pack_start(group, False, False, 0)
        return page

    @staticmethod
    def _synonyms_label(synonyms) -> Gtk.Label:
        return _wrap_label("Similar: " + ", ".join(synonyms), "ds-caption", "ds-text-muted")

    def _examples_page(self, examples) -> Gtk.Widget:
        """Sentences using the word, the word in bold."""
        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        for example in examples:
            page.pack_start(_wrap_label(_html_markup(example), markup=True), False, False, 0)
        return page

    # ---- actions -----------------------------------------------------

    def _on_clear(self, _btn):
        self.set_source_text("")
        self.focus_source()

    def _on_copy(self, _btn):
        if self.copy_translation():
            self._show_copied()

    def _show_copied(self):
        """Say "copied" on the button itself, for a moment — a status line
        would sit over the very translation that was just copied."""
        if self._copied_timeout:
            GLib.source_remove(self._copied_timeout)
        self._copy_icon.set_from_icon_name(COPIED_ICON, Gtk.IconSize.SMALL_TOOLBAR)
        self.btn_copy.get_style_context().add_class("ds-button-done")
        self.btn_copy.set_tooltip_text("Copied")
        self._copied_timeout = GLib.timeout_add(
            COPIED_FEEDBACK_MS, self._reset_copy_button)

    def _reset_copy_button(self):
        self._copied_timeout = None
        self._copy_icon.set_from_icon_name(COPY_ICON, Gtk.IconSize.SMALL_TOOLBAR)
        self.btn_copy.get_style_context().remove_class("ds-button-done")
        self.btn_copy.set_tooltip_text(COPY_TOOLTIP)
        return False

    # ---- speech -------------------------------------------------------

    def stop_audio(self):
        """Silence the panel, and drop any audio still downloading."""
        self._speech_id += 1
        self._speech_pending = False
        tts.stop()
        self._sync_speak_button()

    def _on_speak(self, _btn):
        # Playing or still downloading, the button is a stop: a sound that
        # starts seconds after the user changed their mind is worse than none.
        if tts.is_playing() or self._speech_pending:
            self.stop_audio()
            return
        text = self.get_translation().strip()
        if not text:
            return
        self._speech_id += 1
        speech_id = self._speech_id
        self._speech_pending = True
        self._sync_speak_button()
        threading.Thread(
            target=self._speech_worker,
            args=(speech_id, text, self._target),
            daemon=True,
        ).start()

    def _speech_worker(self, speech_id: int, text: str, lang: str):
        try:
            data = tts.audio(text, lang)
        except tts.SpeechError as exc:
            GLib.idle_add(self._on_speech_failure, speech_id, str(exc))
            return
        GLib.idle_add(self._on_audio, speech_id, data)

    def _on_audio(self, speech_id: int, data: bytes):
        if speech_id != self._speech_id:
            # The translation moved on while this was downloading.
            return False
        self._speech_pending = False
        self._set_status("")
        tts.play(data, self._on_playback_done)
        self._sync_speak_button()
        return False

    def _on_speech_failure(self, speech_id: int, message: str):
        if speech_id != self._speech_id:
            return False
        self._speech_pending = False
        self._sync_speak_button()
        self._set_status(message, error=True)
        self._start_countdown()
        # A language that turned out to have no voice takes the button with it.
        self._update_actions()
        return False

    def _on_playback_done(self, error: str | None):
        if error:
            self._set_status(error, error=True)
        self._sync_speak_button()

    def _sync_speak_button(self):
        playing = tts.is_playing()
        self._speak_icon.set_from_icon_name(
            "media-playback-stop-symbolic" if playing else "audio-volume-high-symbolic",
            Gtk.IconSize.SMALL_TOOLBAR)
        if self._speech_pending:
            self._speak_spinner.start()
            self._speak_face.set_visible_child_name("loading")
            tooltip = "Generating audio… (Ctrl+P to cancel)"
        else:
            self._speak_spinner.stop()
            self._speak_face.set_visible_child_name("icon")
            tooltip = "Stop (Ctrl+P)" if playing else "Listen to the translation (Ctrl+P)"
        self.btn_speak.set_tooltip_text(tooltip)
