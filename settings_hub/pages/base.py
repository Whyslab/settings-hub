"""Common page machinery: lazy build, refresh on show, reveal a row."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Graphene", "1.0")
from gi.repository import GLib, Graphene, Gtk  # noqa: E402

from .. import registry, strings  # noqa: E402
from ..history import History  # noqa: E402
from ..widgets.clamp import Clamp  # noqa: E402
from ..widgets.icons import page_icon  # noqa: E402
from ..widgets.rows import Group, Row  # noqa: E402
from ..workers import Workers  # noqa: E402


@dataclass
class Context:
    """What a page may use from the window."""

    history: History
    workers: Workers
    status: Callable[[str], None]  # one line at the bottom of the window
    undo_last: Callable[[], None]
    backends: dict[str, Any] = field(default_factory=dict)  # by History backend name
    settings: Any = None  # settings.Settings: the window's own settings
    return_to: Callable[[str], None] | None = None  # undo everything after a group
    undo_group: Callable[[list[str]], None] | None = None  # undo these groups (a mode)
    redo_last: Callable[[], None] | None = None  # Ctrl+Shift+Z
    open_page: Callable[[str], None] | None = None  # "page" or "page#row"


class Page:
    def __init__(self, page_id: str, ctx: Context) -> None:
        self.page_id = page_id
        self.ctx = ctx
        self.rows: dict[str, Row] = {}  # row id -> row, for search results
        self._box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self._box.add_css_class("sh-page")
        self.widget = Gtk.ScrolledWindow(vexpand=True, hexpand=True)
        # Sideways too: else the widest row would keep the whole window from narrowing.
        self.widget.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        self._box.append(self._hero())
        self.widget.set_child(Clamp(self._box))
        self.build()

    def _hero(self) -> Gtk.Widget:
        """The page's heading: its coloured icon, title and what it is for.
        It scrolls with the page, so the rows get the whole height."""
        hero = Gtk.Box(spacing=16)
        hero.add_css_class("sh-hero")
        hero.append(page_icon(self.page_id, 44))
        texts = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3,
                        valign=Gtk.Align.CENTER, hexpand=True)
        self.hero_title = Gtk.Label(label=registry.title(self.page_id), xalign=0, wrap=True)
        self.hero_title.add_css_class("sh-hero-title")
        texts.append(self.hero_title)
        about = strings.PAGE_ABOUT.get(self.page_id, "")
        self.hero_about = Gtk.Label(label=about, xalign=0, wrap=True, visible=bool(about))
        self.hero_about.add_css_class("sh-hero-about")
        texts.append(self.hero_about)
        self.hero_summary = Gtk.Label(xalign=0, wrap=True, visible=False)
        self.hero_summary.add_css_class("sh-hero-summary")
        texts.append(self.hero_summary)
        hero.append(texts)
        return hero

    def set_summary(self, text: str, level: str = "") -> None:
        """What is the case right now, under the page's title ("G435 headset, 25 %").
        level: "" or "sh-warning" for something to look at."""
        self.hero_summary.set_label(text)
        self.hero_summary.set_visible(bool(text))
        self.hero_summary.remove_css_class("sh-warning")
        if level:
            self.hero_summary.add_css_class(level)

    # ---- for subclasses ------------------------------------------------

    def build(self) -> None:
        """Create the widgets (called once)."""
        raise NotImplementedError

    def refresh(self) -> None:
        """Re-read the sources and update widgets without firing handlers.

        Called every time the window is shown and every time the page is
        opened: the window keeps no state of its own.
        """

    def confirm(self, message: str, detail: str, ok: str, on_yes, on_no=None) -> None:
        """Ask before an action that is hard to take back. Cancel is the default."""
        dialog = Gtk.AlertDialog(message=message, detail=detail,
                                 buttons=[ok, strings.HISTORY_CONFLICT_CANCEL],
                                 cancel_button=1, default_button=1, modal=True)

        def answered(dlg, result) -> None:
            try:
                choice = dlg.choose_finish(result)
            except GLib.Error:
                choice = 1  # dismissed
            if choice == 0:
                on_yes()
            elif on_no is not None:
                on_no()

        dialog.choose(self.widget.get_root(), None, answered)

    def add_group(self, group: Group) -> Group:
        self._box.append(group)
        return group

    # ---- used by the window --------------------------------------------

    def focus_first(self) -> bool:
        return self._box.child_focus(Gtk.DirectionType.TAB_FORWARD)

    def reveal(self, row_id: str) -> None:
        """Scroll to a row and tint it for a moment (opened from search)."""
        row = self.rows.get(row_id)
        if row is None:
            return
        opened = False
        parent = row.get_parent()
        while parent is not None:  # a folded group shows the row first
            if isinstance(parent, Group) and not parent.expanded:
                parent.set_expanded(True, animate=False)
                opened = True
            parent = parent.get_parent()
        if opened:  # laid out on the next frame; focus and scroll then
            GLib.idle_add(self._reveal_now, row)
        else:
            self._reveal_now(row)

    def _reveal_now(self, row: Row) -> bool:
        row.grab_focus()  # the viewport scrolls to the focused child
        row.highlight()
        GLib.idle_add(self._scroll_to, row)
        return False  # once, when called from idle

    def _scroll_to(self, row: Gtk.Widget) -> bool:
        """Put the row near the top, with its group heading still visible."""
        ok, point = row.compute_point(self._box, Graphene.Point())
        if ok:
            adj = self.widget.get_vadjustment()
            top = max(0.0, point.y - 40)
            adj.set_value(min(top, adj.get_upper() - adj.get_page_size()))
        return False

