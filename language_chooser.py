import gi
gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
from gi.repository import Gtk, Gdk, Pango
import translate as translate_mod
from design import add_classes

STAR_ON = "starred-symbolic"
STAR_OFF = "non-starred-symbolic"


class LanguageChooser(Gtk.Box):
    """The full language list: search it, pick one, star the ones worth keeping.

    A page of the panel, not a window of its own: it takes the panel's place
    while it is open (TranslatorPanel.show_languages) and gives it back when it
    closes. It used to be a modal Gtk.Dialog, and under XWayland (back when
    the app was GTK3) that second toplevel intermittently froze after its
    first frame; a page also keeps the chooser where the panel is.

    `on_closed(self)` is called once it is closed: the chosen code is `chosen`
    (None if it was closed without picking); the favourites it was left with
    are read off `favorites`, and those survive a chooser that picked nothing —
    starring is a change of its own, not something the caller only gets as a
    side effect of a selection.
    """

    def __init__(self, favorites, on_closed, height: int):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.set_name("lang-chooser-body")
        # The panel is as tall as its content, and a list of every language
        # would ask for all of it: a fixed height instead, the panel's cap.
        self.set_size_request(-1, height)
        self.favorites = list(dict.fromkeys(favorites))
        self.chosen: str | None = None
        self._on_closed = on_closed
        self._closed = False
        self._query = ""
        # Row -> code. The rows are only ever reached through this, which keeps
        # the mapping off the widgets and the rows' Python wrappers alive.
        self._codes: dict[Gtk.ListBoxRow, str] = {}
        # The favourites as the chooser opened: they decide the order, and
        # starring while it is open does not move rows (see _build_ui).
        self._pinned = set(self.favorites)
        self._build_ui()

    def _build_ui(self):
        self.search = Gtk.SearchEntry()
        add_classes(self.search, "ds-entry")
        self.search.set_placeholder_text("Search language")
        self.search.connect("search-changed", self._on_search_changed)
        # Enter takes whatever the search narrowed the list down to, so a
        # language is three keystrokes away without touching the mouse.
        self.search.connect("activate", self._on_search_activate)

        self.listbox = Gtk.ListBox()
        add_classes(self.listbox, "ds-list")
        add_classes(self.listbox, "ds-view")
        # Rows are activated, never selected: picking one closes the chooser,
        # so a selection would only ever be a highlight left behind.
        self.listbox.set_selection_mode(Gtk.SelectionMode.NONE)
        self.listbox.set_filter_func(self._filter_row)
        self.listbox.set_header_func(self._update_header)
        self.listbox.connect("row-activated", self._on_row_activated)
        # Favourites first, then the rest, each in LANGUAGES order. The order is
        # fixed when the chooser opens: a row jumping away from under the
        # pointer the moment its star is clicked would be worse than a list
        # that only catches up next time.
        languages = translate_mod.LANGUAGES
        for code, name in ([e for e in languages if e[0] in self._pinned]
                           + [e for e in languages if e[0] not in self._pinned]):
            self.listbox.append(self._build_row(code, name))

        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroll.set_vexpand(True)
        scroll.set_child(self.listbox)

        close = Gtk.Button(label="Close")
        add_classes(close, "ds-button")
        close.set_tooltip_text("Back to the translation (Esc)")
        close.connect("clicked", lambda _b: self.close())
        close.set_halign(Gtk.Align.END)

        self.append(self.search)
        self.append(scroll)
        self.append(close)

    def _build_row(self, code: str, name: str) -> Gtk.ListBoxRow:
        starred = code in self.favorites

        star = Gtk.ToggleButton()
        star.set_name("btn-star")
        add_classes(star, "ds-button-bare", "ds-text-muted", "ds-toggle-accent")
        star.set_icon_name(STAR_ON if starred else STAR_OFF)
        star.set_active(starred)
        star.set_tooltip_text("Keep in the selector")
        star.connect("toggled", self._on_star_toggled, code)

        label = Gtk.Label(label=name, xalign=0)
        label.set_ellipsize(Pango.EllipsizeMode.END)

        content = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        label.set_hexpand(True)
        content.append(label)
        # The star is a button inside the row, so clicking it toggles the
        # favourite instead of activating the row it sits in.
        content.append(star)

        row = Gtk.ListBoxRow()
        row.set_name("lang-row")
        row.set_child(content)
        self._codes[row] = code
        return row

    # ---- public API -------------------------------------------------

    def focus_search(self):
        self.search.grab_focus()

    def close(self):
        """Close without picking (or after _choose): hand the panel back."""
        if self._closed:
            return
        self._closed = True
        self._on_closed(self)

    def handle_key(self, keyval) -> bool:
        # Called by the panel before the focused widget sees the key, which is
        # the whole point: Gtk.SearchEntry answers Escape by clearing its own
        # text, so otherwise Escape would never close the chooser while the
        # search box has the focus it is given on open.
        if keyval == Gdk.KEY_Escape:
            self.close()
            return True
        return False

    # ---- events -------------------------------------------------------

    def _update_header(self, row: Gtk.ListBoxRow, before: Gtk.ListBoxRow | None):
        # A line where the favourites end. GTK passes the previous *visible*
        # row, so it follows the search filter: no line when either group has
        # been filtered away entirely.
        boundary = (before is not None and self._codes[before] in self._pinned
                    and self._codes[row] not in self._pinned)
        if boundary and row.get_header() is None:
            separator = Gtk.Separator()
            add_classes(separator, "ds-separator")
            row.set_header(separator)
        elif not boundary and row.get_header() is not None:
            row.set_header(None)

    def _filter_row(self, row: Gtk.ListBoxRow) -> bool:
        return translate_mod.language_matches(self._codes[row], self._query)

    def _on_search_changed(self, entry):
        self._query = entry.get_text()
        self.listbox.invalidate_filter()

    def _on_search_activate(self, _entry):
        # Rows were added in display order (favourites first), and _codes keeps
        # insertion order, so the first match is the first row the user sees.
        for row, code in self._codes.items():
            if translate_mod.language_matches(code, self._query):
                self._choose(code)
                return

    def _on_row_activated(self, _listbox, row):
        self._choose(self._codes[row])

    def _on_star_toggled(self, button, code: str):
        starred = button.get_active()
        if starred and code not in self.favorites:
            self.favorites.append(code)
        elif not starred and code in self.favorites:
            self.favorites.remove(code)
        button.set_icon_name(STAR_ON if starred else STAR_OFF)

    def _choose(self, code: str):
        self.chosen = code
        self.close()

