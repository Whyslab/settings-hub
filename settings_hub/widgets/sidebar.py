"""Sidebar: search field, page list grouped by section, search results.

With an empty search field it lists "Home" (the tiles) and then the pages,
grouped, each with its line icon. While text is typed the same list shows search results instead
("Page" or "Page -> row"). Enter in the field opens the first result; Down
moves into the list. Emits "open" with (page_id, row_id or "").

set_narrow(True) folds it to a strip of icons (the names are tooltips); the search
button, or Ctrl+F, opens it again for as long as the search is used.
"""

from __future__ import annotations

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Pango", "1.0")
from gi.repository import GLib, GObject, Gtk, Pango  # noqa: E402

from .. import registry, search, strings  # noqa: E402
from ..home import HOME  # noqa: E402
from .icons import icon, page_icon  # noqa: E402

WIDTH = 256
COMPACT_WIDTH = 64


class NavRow(Gtk.ListBoxRow):
    def __init__(self, page: registry.PageInfo, row_id: str | None = None,
                 row_title: str | None = None) -> None:
        super().__init__()
        self.page_id = page.id
        self.group = page.group
        self.row_id = row_id
        self.set_child(_row_box(page.id, registry.title(page.id), row_title))
        self.label = registry.title(page.id)


class HomeRow(Gtk.ListBoxRow):
    """The first row: back to the tiles."""

    def __init__(self) -> None:
        super().__init__()
        self.page_id = HOME
        self.group = HOME
        self.row_id = None
        self.set_child(_row_box(HOME, strings.HOME_TITLE, None))
        self.label = strings.HOME_TITLE


def _row_box(icon_name: str, title: str, row_title: str | None) -> Gtk.Widget:
    box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
    box.append(icon(icon_name, 20) if icon_name == HOME else page_icon(icon_name, 20))
    texts = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, valign=Gtk.Align.CENTER)
    texts.append(Gtk.Label(label=title, xalign=0,
                           ellipsize=Pango.EllipsizeMode.END))
    if row_title:
        sub = Gtk.Label(label=row_title, xalign=0, ellipsize=Pango.EllipsizeMode.END)
        sub.add_css_class("sh-subtitle")
        texts.append(sub)
    box.append(texts)
    return box


class Sidebar(Gtk.Box):
    __gsignals__ = {
        "open": (GObject.SignalFlags.RUN_FIRST, None, (str, str)),
    }

    def __init__(self, width: int = WIDTH, search_limit: int = 20) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self.add_css_class("sh-sidebar")
        self.width = width
        self.search_limit = search_limit
        self.set_size_request(self.width, -1)
        self.set_hexpand(False)
        self._index = search.Index()
        self._suppress = False

        self.entry = Gtk.SearchEntry(placeholder_text=strings.SEARCH_PLACEHOLDER)
        # Its natural width would otherwise widen the sidebar past WIDTH.
        self.entry.set_width_chars(1)
        self.entry.set_max_width_chars(1)
        self.entry.connect("search-changed", self._on_search_changed)
        self.entry.connect("activate", self._on_entry_activate)
        self.entry.connect("changed", lambda *_: self._fold())  # at once, not when it settles
        focus = Gtk.EventControllerFocus()
        focus.connect("leave", lambda *_: GLib.idle_add(self._fold))
        self.entry.add_controller(focus)
        self.append(self.entry)
        self.search_button = Gtk.Button(visible=False, halign=Gtk.Align.CENTER)
        self.search_button.add_css_class("sh-nav-search")
        self.search_button.set_child(icon("search", 18))
        self.search_button.set_tooltip_text(strings.SEARCH_PLACEHOLDER)
        self.search_button.update_property([Gtk.AccessibleProperty.LABEL],
                                           [strings.SEARCH_PLACEHOLDER])
        self.search_button.connect("clicked", lambda *_: self.focus_search())
        self.append(self.search_button)

        self.list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.SINGLE)
        self.list.add_css_class("sh-nav")
        self.list.set_header_func(self._header)
        self.list.connect("row-activated", self._on_row_activated)
        self.list.connect("row-selected", self._on_row_selected)
        self.list.set_placeholder(self._nothing_found())
        scroller = Gtk.ScrolledWindow(vexpand=True)
        scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroller.set_child(self.list)
        self.append(scroller)

        self._searching = False
        self.narrow = False  # the window has no room for the names
        self.compact = False  # ...and they are hidden now
        self._fill_pages()

    def set_width(self, width: int) -> None:
        """The General page's "sidebar width": applied without a restart."""
        self.width = max(140, int(width))
        if not self.compact:
            self.set_size_request(self.width, -1)

    def set_narrow(self, narrow: bool) -> None:
        if narrow != self.narrow:
            self.narrow = narrow
            self._fold()

    def _fold(self, searching: bool = False) -> bool:
        """Only icons in a narrow window, unless the search is in use."""
        root = self.get_root()
        focus = root.get_focus() if root is not None else None
        in_use = (searching or bool(self.entry.get_text())
                  or (focus is not None and focus.is_ancestor(self.entry)))
        compact = self.narrow and not in_use
        if compact != self.compact:
            self.compact = compact
            self.set_size_request(COMPACT_WIDTH if compact else self.width, -1)
            (self.add_css_class if compact else self.remove_css_class)("sh-compact")
            self.entry.set_visible(not compact)
            self.search_button.set_visible(compact)
            self._show_names()
            self.list.invalidate_headers()
        return False  # also an idle callback: once

    def _show_names(self) -> None:
        for row in self._rows():
            row.get_child().get_last_child().set_visible(not self.compact)
            row.get_child().set_halign(Gtk.Align.CENTER if self.compact else Gtk.Align.FILL)
            row.set_tooltip_text(row.label if self.compact else None)
            row.update_property([Gtk.AccessibleProperty.LABEL], [row.label])

    @staticmethod
    def _nothing_found() -> Gtk.Widget:
        label = Gtk.Label(label=strings.SEARCH_NOTHING, margin_top=12)
        label.add_css_class("sh-dim")
        return label

    # ---- content ----------------------------------------------------------

    def _fill_pages(self) -> None:
        self._searching = False
        self.list.remove_all()
        self.list.append(HomeRow())
        for page in registry.PAGES:
            self.list.append(NavRow(page))
        self._show_names()
        self.list.invalidate_headers()

    def _fill_results(self, results: list[search.Result]) -> None:
        self._searching = True
        self.list.remove_all()
        for r in results:
            self.list.append(NavRow(registry.get(r.page_id), r.row_id, r.row_title))
        self.list.invalidate_headers()

    def _header(self, row: NavRow, before: NavRow | None) -> None:
        if (self._searching or row.group == HOME
                or (before is not None and before.group == row.group)):
            row.set_header(None)
            return
        if self.compact:
            line = Gtk.Separator()
            line.add_css_class("sh-nav-line")
            row.set_header(line)
            return
        label = Gtk.Label(label=strings.GROUPS[row.group], xalign=0)
        label.add_css_class("sh-nav-header")
        row.set_header(label)

    # ---- state --------------------------------------------------------------

    def select_page(self, page_id: str) -> None:
        """Mark the page as current without emitting "open" again."""
        if self._searching:
            return
        for row in self._rows():
            if row.page_id == page_id:
                self._suppress = True
                self.list.select_row(row)
                self._suppress = False
                return

    def focus_search(self) -> None:
        self._fold(searching=True)
        self.entry.grab_focus()
        self.entry.select_region(0, -1)

    def focus_list(self) -> None:
        row = self.list.get_selected_row() or self.list.get_row_at_index(0)
        if row is not None:
            row.grab_focus()

    def contains_focus(self, widget: Gtk.Widget | None) -> bool:
        while widget is not None:
            if widget is self:
                return True
            widget = widget.get_parent()
        return False

    def clear_search(self) -> bool:
        """Empty the search field; True if there was something to clear."""
        if not self.entry.get_text():
            return False
        self.entry.set_text("")
        return True

    @property
    def searching(self) -> bool:
        return self._searching

    def _rows(self) -> list[NavRow]:
        out = []
        i = 0
        while (row := self.list.get_row_at_index(i)) is not None:
            out.append(row)
            i += 1
        return out

    # ---- signals ------------------------------------------------------------

    def _on_search_changed(self, entry: Gtk.SearchEntry) -> None:
        text = entry.get_text()
        if text.strip():
            self._fill_results(self._index.search(text, limit=self.search_limit))
        else:
            self._fill_pages()
            self.emit("open", "", "")  # re-select the page that is shown

    def _on_entry_activate(self, entry: Gtk.SearchEntry) -> None:
        # Search from the text itself: Enter can come before the field's
        # delayed search-changed has filled the list.
        results = self._index.search(entry.get_text(), limit=1)
        if results:
            first = results[0]
            entry.set_text("")
            self.emit("open", first.page_id, first.row_id or "")
            root = self.get_root()
            focus = root.get_focus() if root is not None else None
            if self.narrow and focus is not None and focus.is_ancestor(entry):
                self.focus_list()  # out of the field: the names fold away again

    def _on_row_activated(self, _list, row: NavRow) -> None:
        self._open_row(row)

    def _on_row_selected(self, _list, row: NavRow | None) -> None:
        # "Home" opens only when activated (click, Enter): the arrow keys
        # select rows as they move, and Up from the first page would otherwise
        # land on the tiles and hide the very list being walked.
        if (row is not None and row.page_id != HOME and not self._suppress
                and not self._searching):
            self.emit("open", row.page_id, "")

    def _open_row(self, row: NavRow) -> None:
        page_id, row_id = row.page_id, row.row_id or ""
        if self._searching:
            # Back to the page list; the field's (delayed) search-changed then
            # refills it and re-selects the page that is shown.
            self.entry.set_text("")
        self.emit("open", page_id, row_id)
