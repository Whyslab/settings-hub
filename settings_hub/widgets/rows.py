"""Rounded groups of rows, the building block of every page (macOS style).

    group = Group(title)            # a dim heading above a rounded box
    row = group.add(Row(label, subtitle, suffix=widget, row_id="undo"))
    group = Group(title, collapsed=True)  # rarely needed: the heading opens it

A row's inner box carries the separator, so separators are inset from the
left like on macOS; the last row has none.
"""

from __future__ import annotations

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import GLib, Gtk  # noqa: E402

from .fold import Fold  # noqa: E402
from .icons import icon  # noqa: E402

HIGHLIGHT_MS = 1500
# Always fit beside the text: a plain box lays them out twice as fast as a Fold.
SMALL = (Gtk.Switch, Gtk.Button)
_highlight_ms = HIGHLIGHT_MS


def set_highlight_ms(value: int) -> None:
    """How long a row from a search result stays tinted (the General page)."""
    global _highlight_ms
    _highlight_ms = max(100, int(value))


def highlight_ms() -> int:
    return _highlight_ms


class Row(Gtk.ListBoxRow):
    def __init__(self, title: str, subtitle: str | None = None,
                 suffix: Gtk.Widget | None = None, row_id: str | None = None,
                 activatable: bool = False, below: Gtk.Widget | None = None) -> None:
        """below: a full-width widget under the title line (a slider)."""
        super().__init__()
        self.row_id = row_id
        self.set_activatable(activatable)
        texts = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2,
                        valign=Gtk.Align.CENTER, hexpand=True)
        self.title_label = Gtk.Label(label=title, xalign=0, wrap=True)
        texts.append(self.title_label)
        self.subtitle_label = Gtk.Label(xalign=0, wrap=True, visible=bool(subtitle))
        self.subtitle_label.add_css_class("sh-subtitle")
        if subtitle:
            self.subtitle_label.set_label(subtitle)
        texts.append(self.subtitle_label)
        if suffix is not None:
            suffix.set_valign(Gtk.Align.CENTER)
        inner: Gtk.Widget
        if suffix is not None and not isinstance(suffix, SMALL):
            inner = Fold(texts, suffix)
        else:  # a page may add its buttons later
            inner = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
            inner.append(texts)
            if suffix is not None:
                inner.append(suffix)
        if below is None:
            inner.add_css_class("sh-row-inner")
            self.set_child(inner)
        else:
            outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
            outer.add_css_class("sh-row-inner")
            outer.append(inner)
            outer.append(below)
            self.set_child(outer)
        self._highlight_source = 0

    def highlight(self) -> None:
        """Tint the row for a moment (a search result was opened)."""
        if self._highlight_source:
            GLib.source_remove(self._highlight_source)
        self.add_css_class("sh-highlight")

        def clear() -> bool:
            self.remove_css_class("sh-highlight")
            self._highlight_source = 0
            return False

        self._highlight_source = GLib.timeout_add(_highlight_ms, clear)


class Group(Gtk.Box):
    def __init__(self, title: str | None = None, note: str | None = None,
                 collapsed: bool = False) -> None:
        """collapsed: a group of rarely needed rows starts folded under its
        heading, which opens and closes it (a long page gets short)."""
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self.heading: Gtk.Label | None = None
        self.revealer: Gtk.Revealer | None = None
        self.toggle: Gtk.Button | None = None
        if not title:
            self.add_css_class("sh-untitled")
        if title:
            self.heading = Gtk.Label(label=title, xalign=0)
            self.heading.add_css_class("sh-group-title")
            if collapsed:
                self.toggle = Gtk.Button(halign=Gtk.Align.START)
                self.toggle.add_css_class("sh-group-toggle")
                inner = Gtk.Box(spacing=6)
                inner.append(self.heading)
                self.chevron = icon("chevron", 14)
                self.chevron.add_css_class("sh-chevron")
                inner.append(self.chevron)
                self.toggle.set_child(inner)
                self.toggle.connect("clicked", lambda *_: self.set_expanded(not self.expanded))
                self.append(self.toggle)
            else:
                self.append(self.heading)
        self.list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
        self.list.add_css_class("sh-group")
        self.list.set_overflow(Gtk.Overflow.HIDDEN)
        self.list.connect("row-activated", self._on_activated)
        body = self
        if self.toggle is not None:
            body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
            self.revealer = Gtk.Revealer(child=body, reveal_child=False,
                                         transition_type=Gtk.RevealerTransitionType.SLIDE_DOWN)
            self.append(self.revealer)
        body.append(self.list)
        if note:
            label = Gtk.Label(label=note, xalign=0, wrap=True)
            label.add_css_class("sh-group-note")
            body.append(label)
        self._handlers: dict[Row, callable] = {}
        self._sync_toggle()

    @property
    def expanded(self) -> bool:
        return self.revealer is None or self.revealer.get_reveal_child()

    def set_expanded(self, on: bool, animate: bool = True) -> None:
        if self.revealer is None:
            return
        duration = self.revealer.get_transition_duration()
        if not animate:
            self.revealer.set_transition_duration(0)
        self.revealer.set_reveal_child(on)
        if not animate:
            self.revealer.set_transition_duration(duration)
        self._sync_toggle()

    def _sync_toggle(self) -> None:
        if self.toggle is None:
            return
        on = self.revealer.get_reveal_child()
        if on:
            self.toggle.add_css_class("sh-open")
        else:
            self.toggle.remove_css_class("sh-open")
        self.toggle.update_state([Gtk.AccessibleState.EXPANDED], [int(on)])

    def add(self, row: Row, on_activate=None) -> Row:
        self.list.append(row)
        if on_activate is not None:
            row.set_activatable(True)
            self._handlers[row] = on_activate
        return row

    def clear(self) -> None:
        self._handlers.clear()
        self.list.remove_all()

    def _on_activated(self, _list, row) -> None:
        handler = self._handlers.get(row)
        if handler is not None:
            handler()
