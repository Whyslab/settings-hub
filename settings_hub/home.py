"""The home screen: tiles with what matters most, a button for every other page.

    home = Home(ctx, open_page, start_search)
    home.widget          # goes into the window's page stack as "home"
    home.refresh()       # re-read every tile (each on its own worker)

Each tile is a view of the same controller its page uses, so a change made on
a tile is applied and logged in History exactly as on the page. The tile's
heading is a button that opens the page.

The search field hands what is typed to the sidebar's search (start_search),
which shows the results.
"""

from __future__ import annotations

import time

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import GLib, Gtk, Pango  # noqa: E402

from . import home_items, registry, strings  # noqa: E402
from . import settings as hub_settings  # noqa: E402
from .controllers import attention  # noqa: E402
from .home_tiles import (  # noqa: E402,F401 -- tests reach the tiles as home.X
    ModesTile,
    NetworkTile,
    PowerTile,
    ScreenTile,
    Seg,
    SoundTile,
    ThemesTile,
    Tile,
    backend,
)
from .widgets.icons import icon, page_icon  # noqa: E402

HOME = "home"  # the window's id for this screen; not a registry page
TILE_PAGES = hub_settings.HOME_TILES  # the default order; the setting "home.tiles" picks
TILE_COLUMNS = 4
NARROW_COLUMNS = 2  # a window (or a text size) the four do not fit
WIDE_TILES = {"screen-sleep": 2, "themes": 2}  # columns; the others take one
SMALL_COLUMNS = 5
NARROW_SMALL_COLUMNS = 3
ATTENTION_EVERY_S = 300  # looked at again while the home screen stays open
RUN_AGAIN_S = 1.0  # a command tile clicked again sooner does not start it twice

# ---- the screen ---------------------------------------------------------------

class Home:
    def __init__(self, ctx, open_page, start_search) -> None:
        self.ctx = ctx
        self.settings = ctx.settings
        self.open_page = open_page  # (page_id, row_id)
        self._start_search = start_search  # (text)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        box.add_css_class("sh-home")

        header = Gtk.Box(spacing=16)
        title = Gtk.Label(label=strings.APP_TITLE, xalign=0, hexpand=True)
        title.add_css_class("sh-home-title")
        header.append(title)
        self.edit_button = Gtk.Button(valign=Gtk.Align.CENTER)
        self.edit_button.add_css_class("sh-home-edit")
        self.edit_button.set_child(icon("edit", 18))
        self.edit_button.set_tooltip_text(strings.HOME_EDIT)
        self.edit_button.update_property([Gtk.AccessibleProperty.LABEL], [strings.HOME_EDIT])
        self.edit_button.connect("clicked", lambda *_: self.edit(True))
        header.append(self.edit_button)
        self.entry = Gtk.SearchEntry(placeholder_text=strings.HOME_SEARCH)
        self.entry.add_css_class("sh-home-search")
        self.entry.set_size_request(300, -1)
        self.entry.set_valign(Gtk.Align.CENTER)
        self.entry.connect("changed", self._typed)
        header.append(self.entry)
        box.append(header)

        self.attention = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8, visible=False)
        self.attention_buttons: list[Gtk.Button] = []
        self._notes: list[attention.Note] = []
        self._keyed: dict[tuple, Gtk.Button] = {}  # what makes a rebuilt button the same one
        self._attention_timer = 0
        box.append(self.attention)

        self.grid = Gtk.Grid(column_spacing=14, row_spacing=12, column_homogeneous=True)
        self.grid.add_css_class("sh-home-tiles")
        self.all_tiles: dict[str, Tile] = {t.page_id: t for t in (
            ScreenTile(self), SoundTile(self), NetworkTile(self),
            PowerTile(self), ModesTile(self), ThemesTile(self))}
        self.tiles: list[Tile] = []
        self._fillers: list[Gtk.Widget] = []
        self._refreshed: set[str] = set()
        box.append(self.grid)
        # Pinned rows, command tiles and a button for every other page; rebuilt
        # whenever the home lists change.
        self.extra = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        box.append(self.extra)

        self.stack = Gtk.Stack(hhomogeneous=False, vhomogeneous=False)
        self.stack.add_named(box, "tiles")
        self.editor = None  # made on the first "Edit" (home_edit.Editor)
        self.widget = Gtk.ScrolledWindow(vexpand=True, hexpand=True)
        # Sideways too: a window narrower than the tiles gets fewer columns (_fit), and
        # must be able to get that narrow: without this it could not be made smaller.
        self.widget.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        self.widget.set_child(self.stack)
        self.columns = TILE_COLUMNS
        self._four_need = 0.0  # the width four columns turned out to need
        self.widget.get_hadjustment().connect("changed", lambda *_: self._fit())
        look = Gtk.Settings.get_default()
        if look is not None:  # another text size: the width four need is not known any more
            for name in ("gtk-font-name", "gtk-xft-dpi"):
                look.connect(f"notify::{name}", lambda *_: self._try_four())
        self.widget.connect("map", lambda *_: self._watch(True))
        self.widget.connect("unmap", lambda *_: self._watch(False))
        self._relayout_queued = False
        self._last_run: dict[tuple[str, str], float] = {}
        self.pin_buttons: dict[str, Gtk.Button] = {}
        self.pin_switches: dict[str, list[Gtk.Switch]] = {}
        self.command_buttons: list[Gtk.Button] = []
        self._layout()
        self.settings.subscribe(self._on_setting)

    # ---- layout ----------------------------------------------------------------

    def _layout(self) -> bool:
        self._relayout_queued = False
        focus = self._focus_place()
        for widget in [*self.all_tiles.values(), *self._fillers]:
            if widget.get_parent() is self.grid:
                self.grid.remove(widget)
        self._fillers = []
        before = set(self.tiles)
        order = [p for p in self.settings.get("home.tiles") if p in self.all_tiles]
        self.tiles = [self.all_tiles[p] for p in order]
        col = row = 0
        for tile in self.tiles:
            span = WIDE_TILES.get(tile.page_id, 1)
            if col + span > self.columns:
                self._fill_row(col, row)  # a wide tile that does not fit leaves a hole
                col, row = 0, row + 1
            self.grid.attach(tile, col, row, span, 1)
            col += span
        if self.tiles:  # empty cells keep the columns equally wide
            self._fill_row(col, row)
        self.grid.set_visible(bool(self.tiles))
        if self._refreshed:  # a tile switched back on shows fresh values, not old ones
            for tile in self.tiles:
                if tile not in before:
                    tile.refresh()
        self._fill_extra()
        self._focus_again(focus)
        self._fit()  # resized while this was waiting
        return False  # also an idle callback: once

    def _focus_place(self) -> Gtk.Widget | tuple | None:
        """Where the keyboard focus is: a widget of a tile, or the key of a button that
        is about to be made anew."""
        root = self.widget.get_root()
        focus = root.get_focus() if root is not None else None
        if focus is None:
            return None
        if any(focus.is_ancestor(tile) for tile in self.all_tiles.values()):
            return focus
        return next((key for key, button in self._keyed.items() if button is focus), None)

    def _forget(self, kind: str) -> None:
        self._keyed = {k: b for k, b in self._keyed.items() if k[0] != kind}

    def _focus_again(self, place: Gtk.Widget | tuple | None) -> None:
        widget = self._keyed.get(place) if isinstance(place, tuple) else place
        if widget is not None and widget.get_root() is not None:
            widget.grab_focus()

    def _fill_row(self, col: int, row: int) -> None:
        for empty in range(col, self.columns):
            filler = Gtk.Box()
            self._fillers.append(filler)
            self.grid.attach(filler, empty, row, 1, 1)

    def _section(self, title: str) -> Gtk.Grid:
        heading = Gtk.Label(label=title, xalign=0)
        heading.add_css_class("sh-group-title")
        self.extra.append(heading)
        grid = Gtk.Grid(column_spacing=12, row_spacing=10, column_homogeneous=True)
        self.extra.append(grid)
        return grid

    @property
    def small_columns(self) -> int:
        return SMALL_COLUMNS if self.columns == TILE_COLUMNS else NARROW_SMALL_COLUMNS

    def _queue_layout(self) -> None:
        if not self._relayout_queued:
            self._relayout_queued = True
            GLib.idle_add(self._layout)

    def _fit(self) -> None:
        """Two columns when four do not fit the window, four again when they do."""
        adj = self.widget.get_hadjustment()
        room = adj.get_page_size()
        if self.editing or self._relayout_queued or room <= 1:
            return
        if self.columns == TILE_COLUMNS and adj.get_upper() > room + 1:
            self._four_need = adj.get_upper()
            self.columns = NARROW_COLUMNS
            self._queue_layout()
        elif self.columns == NARROW_COLUMNS and room >= self._four_need:
            self._try_four()

    def _try_four(self) -> None:
        if self.columns != TILE_COLUMNS:
            self.columns = TILE_COLUMNS  # _fit goes back to two if they still do not fit
            self._queue_layout()

    # ---- what needs a look -----------------------------------------------------

    def _watch(self, on: bool) -> None:
        if self._attention_timer:
            GLib.source_remove(self._attention_timer)
            self._attention_timer = 0
        if on:
            self._attention_timer = GLib.timeout_add_seconds(ATTENTION_EVERY_S, self._look_again)

    def _look_again(self) -> bool:
        self.look()
        return True

    def look(self) -> None:
        if not self.settings.get("behavior.attention"):
            self.show_attention([])
            return
        self.ctx.workers.submit(attention.WORKER,
                                lambda: attention.collect(attention.sources()),
                                self._looked, key="look")

    def _looked(self, notes: list[attention.Note] | None, error: BaseException | None) -> None:
        if error is None and self.settings.get("behavior.attention"):
            self.show_attention(notes or [])

    def show_attention(self, notes: list[attention.Note]) -> None:
        if notes == self._notes:
            return  # the same: keep the focus where it is
        self._notes = list(notes)
        focus = self._focus_place()
        while (child := self.attention.get_first_child()) is not None:
            self.attention.remove(child)
        self.attention_buttons = [self._attention_button(n) for n in notes]
        self._forget("note")
        for note, button in zip(notes, self.attention_buttons, strict=True):
            self.attention.append(button)
            self._keyed["note", note.page_id, note.row_id, note.title] = button
        self.attention.set_visible(bool(notes))
        self._focus_again(focus)

    def _attention_button(self, note: attention.Note) -> Gtk.Button:
        button = Gtk.Button()
        button.add_css_class("sh-attention")
        inner = Gtk.Box(spacing=12)
        inner.append(page_icon(note.page_id, 22))
        texts = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, hexpand=True,
                        valign=Gtk.Align.CENTER)
        title = Gtk.Label(label=note.title, xalign=0, wrap=True)
        title.add_css_class("sh-attention-title")
        texts.append(title)
        if note.detail:
            detail = Gtk.Label(label=note.detail, xalign=0, wrap=True,
                               wrap_mode=Pango.WrapMode.WORD_CHAR)
            detail.add_css_class("sh-dim")
            detail.add_css_class("sh-small-text")
            texts.append(detail)
        inner.append(texts)
        inner.append(icon("chevron", 14))
        button.set_child(inner)
        button.update_property([Gtk.AccessibleProperty.LABEL],
                               [f"{strings.ATT_TITLE}: {note.title}. {note.detail}"])
        button.connect("clicked", lambda *_: self.open_page(note.page_id, note.row_id))
        return button

    def _place(self, grid: Gtk.Grid, widgets: list[Gtk.Widget]) -> None:
        columns = self.small_columns
        for index, widget in enumerate(widgets):
            grid.attach(widget, index % columns, index // columns, 1, 1)
        for empty in range(len(widgets), columns):  # one short row keeps widths
            grid.attach(Gtk.Box(), empty, 0, 1, 1)

    def _fill_extra(self) -> None:
        while (child := self.extra.get_first_child()) is not None:
            self.extra.remove(child)
        self.pin_buttons = {}
        self.pin_switches = {}
        self.command_buttons = []
        for kind in ("page", "pin", "command"):
            self._forget(kind)
        pins = home_items.valid_pins(self.settings.get("home.pins"))
        if pins:
            self._place(self._section(strings.HOME_PINS), [self._pin_tile(p) for p in pins])
        commands = self.settings.get("home.commands")
        if commands:
            self._place(self._section(strings.HOME_COMMANDS),
                        [self._command_tile(c) for c in commands])
        shown = {t.page_id for t in self.tiles}
        others = [p for p in registry.PAGES if p.id not in shown]
        small = Gtk.Grid(column_spacing=12, row_spacing=10, column_homogeneous=True)
        for index, page in enumerate(others):
            button = Gtk.Button()
            button.add_css_class("sh-small")
            inner = Gtk.Box(spacing=10)
            inner.append(page_icon(page.id, 20))
            # Whole words on up to two lines: a three-word title fits a narrow column.
            inner.append(Gtk.Label(label=registry.title(page.id), xalign=0, hexpand=True,
                                   wrap=True, wrap_mode=Pango.WrapMode.WORD, lines=2,
                                   ellipsize=Pango.EllipsizeMode.END, width_chars=6))
            button.set_child(inner)
            button.set_tooltip_text(registry.title(page.id))
            button.connect("clicked", lambda *_a, pid=page.id: self.open_page(pid, ""))
            self._keyed["page", page.id] = button
            small.attach(button, index % self.small_columns, index // self.small_columns, 1, 1)
        self.extra.append(small)

    @staticmethod
    def _two_lines(top: str, below: str) -> Gtk.Box:
        texts = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, hexpand=True,
                        valign=Gtk.Align.CENTER)
        name = Gtk.Label(label=top, xalign=0, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR,
                         lines=2, ellipsize=Pango.EllipsizeMode.END, width_chars=6)
        texts.append(name)
        dim = Gtk.Label(label=below, xalign=0, ellipsize=Pango.EllipsizeMode.END,
                        width_chars=6)
        dim.add_css_class("sh-dim")
        dim.add_css_class("sh-small-text")
        texts.append(dim)
        return texts

    def _pin_tile(self, pin: home_items.Pin) -> Gtk.Button:
        button = Gtk.Button()
        button.add_css_class("sh-small")
        button.add_css_class("sh-pin")
        inner = Gtk.Box(spacing=10)
        inner.append(page_icon(pin.page_id, 20))
        inner.append(self._two_lines(pin.row_title, pin.page_title))
        if pin.switch:
            switch = Gtk.Switch(valign=Gtk.Align.CENTER, can_target=False, can_focus=False,
                                active=bool(self.settings.get(pin.switch)))
            inner.append(switch)
            self.pin_switches.setdefault(pin.switch, []).append(switch)
            button.set_tooltip_text(pin.row_title)
            button.connect("clicked", lambda *_a, k=pin.switch: self.flip(k))
        else:
            button.set_tooltip_text(strings.HOME_PIN_OPEN.format(page=pin.page_title,
                                                                 row=pin.row_title))
            button.connect("clicked", lambda *_a, p=pin: self.open_page(p.page_id, p.row_id))
        button.set_child(inner)
        self.pin_buttons[pin.address] = button
        self._keyed["pin", pin.address] = button
        return button

    def _command_tile(self, command: dict) -> Gtk.Button:
        button = Gtk.Button()
        button.add_css_class("sh-small")
        button.add_css_class("sh-command")
        inner = Gtk.Box(spacing=10)
        inner.append(icon("command", 18))
        inner.append(self._two_lines(command["name"], command["cmd"]))
        button.set_child(inner)
        button.set_tooltip_text(strings.HOME_RUN.format(cmd=command["cmd"]))
        button.connect("clicked", lambda *_a, c=command: self.run(c))
        self.command_buttons.append(button)
        self._keyed["command", command["name"], command["cmd"]] = button
        return button

    # ---- changes ---------------------------------------------------------------

    def change(self, key: str, value) -> bool:
        """Set a window setting and log it in History; False if it was refused."""
        before = self.settings.get(key)
        try:
            self.settings.set(key, value)
        except (KeyError, ValueError):
            return False
        after = self.settings.get(key)
        if before != after:
            self.ctx.history.record([(hub_settings.SettingsApplier.backend, key,
                                      strings.HUB_SETTINGS[key][0], before, after)])
        return True

    def flip(self, key: str) -> None:
        if self.change(key, not self.settings.get(key)):
            self.ctx.status(strings.HUB_APPLIED.format(name=strings.HUB_SETTINGS[key][0]))

    def run(self, command: dict) -> None:
        now = time.monotonic()
        key = (command["name"], command["cmd"])
        if now - self._last_run.get(key, -RUN_AGAIN_S) < RUN_AGAIN_S:
            return  # a double click starts it once
        try:
            home_items.run_command(command["cmd"])
        except OSError as exc:  # a retry right away is allowed
            self.ctx.status(strings.HOME_RUN_FAILED.format(name=command["name"], error=exc))
            return
        self._last_run[key] = now
        self.ctx.status(strings.HOME_RAN.format(name=command["name"]))

    def _on_setting(self, key: str, value) -> None:
        if key.startswith("home."):
            self.columns = TILE_COLUMNS  # other tiles, another width: _fit looks again
            self._queue_layout()  # after the click that changed it has finished
            if self.editor is not None:
                self.editor.fill_later()
            return
        if key == "behavior.attention":
            self.look()
        for switch in self.pin_switches.get(key, []):  # flipped elsewhere, or undone
            switch.set_active(bool(value))

    @property
    def editing(self) -> bool:
        return self.stack.get_visible_child_name() == "edit"

    def edit(self, on: bool) -> None:
        """Show the editor of the home lists in place of the tiles, or go back."""
        if on and self.editor is None:
            from .home_edit import Editor
            self.editor = Editor(self)
            self.stack.add_named(self.editor.widget, "edit")
        if on:
            self.editor.fill()
        self.stack.set_visible_child_name("edit" if on else "tiles")
        if not on:
            self.edit_button.grab_focus()
            self._fit()  # the window may have been resized meanwhile

    def _refresh_tile(self, tile: Tile) -> None:
        self._refreshed.add(tile.page_id)  # the window has shown the tiles at least once
        tile.refresh()

    def refresh(self) -> None:
        self.look()
        for tile in self.tiles:
            self._refresh_tile(tile)

    def focus_first(self) -> bool:
        if self.editing:
            return self.editor.done.grab_focus()
        if not self.tiles:
            return self.entry.grab_focus()
        return self.tiles[0].top.get_first_child().grab_focus()

    def _typed(self, entry: Gtk.SearchEntry) -> None:
        text = entry.get_text()
        if text:
            entry.set_text("")  # the sidebar's field takes it from here
            self._start_search(text)
