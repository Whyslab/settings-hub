"""The "Clipboard" page: cliphist's history, how much it keeps, a pause.

The list shows the newest LIST_MAX items that match the search; a click copies
one again, the cross deletes it (not undoable, cliphist forgets it). "How many
to keep" is one History entry; the pause, deleting and wiping are not
(contents never go to History).
"""

from __future__ import annotations

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
gi.require_version("Pango", "1.0")
from gi.repository import Gdk, GLib, Gtk, Pango  # noqa: E402

from .. import strings  # noqa: E402
from ..backends import clipboard as cb  # noqa: E402
from ..widgets.rows import Group, Row  # noqa: E402
from .base import Page  # noqa: E402

LIST_MAX = 60
THUMBS_MAX = 12  # pictures decoded for a preview per fill
THUMB_PX = 48
SETTLE_MS = 600


def one_line(text: str, limit: int = 90) -> str:
    text = " ".join(text.split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


class ClipboardPage(Page):
    def build(self) -> None:
        backend = self.ctx.backends.get(cb.BACKEND)
        if backend is None:
            backend = cb.Backend(self.ctx.workers)
            cb.register(self.ctx.history, backend)
            self.ctx.backends[cb.BACKEND] = backend
        self.backend = backend
        self.info: cb.Info | None = None
        self._quiet = False
        self._settle = 0
        self._series_before: int | None = None
        self._max_writes = 0  # a probe read before the write must not put the old value back
        self._fill_gen = 0
        titles = {k: v[0] for k, v in strings.PAGES["clipboard"]["rows"].items()}

        self.banner = self.add_group(Group())
        banner = self.banner.add(Row(strings.CLIP_NO_CLIPHIST))
        banner.title_label.add_css_class("sh-warning")
        self.banner.set_visible(False)

        state = self.add_group(Group(strings.CLIP_STATE_GROUP))
        self.recording = Gtk.Switch(valign=Gtk.Align.CENTER)
        self.recording.connect("notify::active", lambda *_: self._toggle_recording())
        self.rows["recording"] = self.recording_row = state.add(Row(
            titles["recording"], strings.CLIP_RECORDING_HINT, suffix=self.recording,
            row_id="recording"))
        self.max_spin = Gtk.SpinButton.new_with_range(cb.MAX_LO, cb.MAX_HI, 10)
        self.max_spin.set_valign(Gtk.Align.CENTER)
        self.max_spin.connect("value-changed", lambda *_: self._max_changed())
        self.rows["max-items"] = state.add(Row(titles["max-items"], strings.CLIP_MAX_HINT,
                                               suffix=self.max_spin, row_id="max-items"))

        self.search = Gtk.SearchEntry(placeholder_text=strings.CLIP_SEARCH, hexpand=True)
        self.search.add_css_class("sh-list-search")
        self.search.connect("search-changed", lambda *_: self._fill())
        self.list_group = self.add_group(Group(strings.CLIP_LIST_GROUP, strings.CLIP_LIST_NOTE))
        self.list_group.insert_child_after(self.search, self.list_group.heading)
        self.rows["list"] = self.list_group.add(Row(strings.CLIP_EMPTY, row_id="list"))

        wipe = self.add_group(Group(strings.CLIP_WIPE_GROUP))
        self.wipe_button = Gtk.Button(label=strings.CLIP_WIPE, valign=Gtk.Align.CENTER)
        self.wipe_button.add_css_class("destructive-action")
        self.wipe_button.connect("clicked", lambda *_: self._ask_wipe())
        self.rows["wipe"] = self.wipe_row = wipe.add(Row(titles["wipe"], "",
                                                         suffix=self.wipe_button,
                                                         row_id="wipe"))

    # ---- page protocol --------------------------------------------------

    def refresh(self) -> None:
        self.ctx.workers.submit(cb.WORKER, self.backend.probe, self._show, key="probe")

    def _show(self, info: cb.Info | None, error: BaseException | None) -> None:
        if error is not None or info is None:
            self.ctx.status(strings.CLIP_READ_FAILED.format(error=error))
            return
        if self.info is not None and (self._settle or self._max_writes):
            info.max_items = self.info.max_items  # a read from before the write: keep ours
        self.info = info
        self.banner.set_visible(not info.installed)
        self._quiet = True
        try:
            on = any(info.recording.values())
            self.recording.set_active(on)
            if not self._settle and not self._max_writes:
                self.max_spin.set_value(info.max_items)
        finally:
            self._quiet = False
        count = len(info.items)
        if info.installed:
            self.set_summary((strings.SUM_CLIP if on else strings.SUM_CLIP_PAUSED).format(
                count=count))
        self.wipe_row.subtitle_label.set_label(strings.CLIP_WIPE_HINT.format(count=count))
        self.wipe_row.subtitle_label.set_visible(True)
        self.wipe_button.set_sensitive(info.installed and count > 0)
        for row_id in ("recording", "max-items", "list"):
            self.rows[row_id].set_sensitive(info.installed)
        self.search.set_sensitive(info.installed)
        self._fill()

    def _fill(self) -> None:
        if self.info is None:
            return
        self._fill_gen += 1
        gen = self._fill_gen
        needle = self.search.get_text().strip().casefold()
        items = [i for i in self.info.items
                 if not needle or needle in i.preview.casefold()]
        self.list_group.clear()
        if not items:
            text = strings.CLIP_NOTHING_FOUND if needle else strings.CLIP_EMPTY
            self.rows["list"] = self.list_group.add(Row(text, row_id="list"))
            return
        thumbs = 0
        for index, item in enumerate(items[:LIST_MAX]):
            row = self._item_row(item)
            self.list_group.add(row, on_activate=lambda i=item: self._copy(i))
            if index == 0:
                self.rows["list"] = row
                row.row_id = "list"
            if item.image and thumbs < THUMBS_MAX:
                thumbs += 1
                self._thumb(item, row, gen)
        if len(items) > LIST_MAX:
            more = Row(strings.CLIP_MORE.format(shown=LIST_MAX, total=len(items)))
            more.title_label.add_css_class("sh-dim")
            self.list_group.add(more)

    def _item_row(self, item: cb.Item) -> Row:
        delete = Gtk.Button(icon_name="window-close-symbolic", valign=Gtk.Align.CENTER)
        delete.add_css_class("flat")
        delete.set_tooltip_text(strings.CLIP_DELETE)
        delete.update_property([Gtk.AccessibleProperty.LABEL], [strings.CLIP_DELETE_A11Y])
        delete.connect("clicked", lambda *_: self._delete(item))
        title = strings.CLIP_IMAGE.format(info=item.image) if item.image else one_line(item.preview)
        row = Row(title, suffix=delete)
        row.title_label.set_wrap(False)
        row.title_label.set_ellipsize(Pango.EllipsizeMode.END)
        row.title_label.set_single_line_mode(True)
        row.set_tooltip_text(strings.CLIP_COPY)
        return row

    def _thumb(self, item: cb.Item, row: Row, gen: int) -> None:
        def done(data: bytes | None, error: BaseException | None) -> None:
            if error is not None or not data or gen != self._fill_gen:
                return
            try:
                texture = Gdk.Texture.new_from_bytes(GLib.Bytes.new(data))
            except GLib.Error:
                return
            picture = Gtk.Picture.new_for_paintable(texture)
            picture.set_content_fit(Gtk.ContentFit.COVER)
            picture.set_size_request(THUMB_PX, THUMB_PX)
            picture.add_css_class("sh-thumb")
            inner = row.get_child()
            if isinstance(inner, Gtk.Box):
                inner.prepend(picture)

        self.ctx.workers.submit(cb.WORKER + "-thumbs", lambda: self.backend.decode(item), done,
                                key=("thumb", item.id))

    # ---- changes --------------------------------------------------------

    def _toggle_recording(self) -> None:
        if self._quiet or self.info is None:
            return
        on = self.recording.get_active()
        job = self.backend.resume if on else self.backend.pause

        def done(_result, error: BaseException | None) -> None:
            if error is not None:
                self.ctx.status(strings.CLIP_FAILED.format(error=error))
            else:
                self.ctx.status(strings.CLIP_RESUMED if on else strings.CLIP_PAUSED)
            # a started watcher shows up in /proc a moment later
            GLib.timeout_add(400, lambda: (self.refresh(), False)[1])

        self.ctx.workers.submit(cb.WORKER, job, done, key="recording")

    def _max_changed(self) -> None:
        if self._quiet or self.info is None:
            return
        if self._series_before is None:
            self._series_before = self.info.max_items
        if self._settle:
            GLib.source_remove(self._settle)
        self._settle = GLib.timeout_add(SETTLE_MS, self._max_rested)

    def _max_rested(self) -> bool:
        self._settle = 0
        before, self._series_before = self._series_before, None
        after = int(self.max_spin.get_value())
        if before == after or self.info is None:
            return False
        self.info.max_items = after
        self._max_writes += 1

        def done(_result, error: BaseException | None) -> None:
            self._max_writes -= 1
            if error is not None:
                self.ctx.status(strings.CLIP_FAILED.format(error=error))
                self.refresh()
                return
            self.ctx.history.record([(cb.BACKEND, cb.MAX_ITEMS, strings.CLIP_HISTORY,
                                      before, after)])
            self.ctx.status(strings.CLIP_HISTORY)

        # a key of its own: a replaced job would lose its History entry
        self.ctx.workers.submit(cb.WORKER, lambda: self.backend.set_max_items(after), done,
                                key=object())
        return False

    def _copy(self, item: cb.Item) -> None:
        def done(_result, error: BaseException | None) -> None:
            if error is not None:
                self.ctx.status(strings.CLIP_FAILED.format(error=error))
                return
            self.ctx.status(strings.CLIP_COPIED)
            GLib.timeout_add(400, lambda: (self.refresh(), False)[1])  # it moved to the top

        self.ctx.workers.submit(cb.WORKER, lambda: self.backend.copy(item), done, key="copy")

    def _delete(self, item: cb.Item) -> None:
        def done(_result, error: BaseException | None) -> None:
            if error is not None:
                self.ctx.status(strings.CLIP_FAILED.format(error=error))
            else:
                self.ctx.status(strings.CLIP_DELETED)
            self.refresh()

        self.ctx.workers.submit(cb.WORKER, lambda: self.backend.delete(item), done,
                                key=("delete", item.id))

    def _ask_wipe(self) -> None:
        count = len(self.info.items) if self.info else 0
        self.confirm(strings.CLIP_WIPE_ASK, strings.CLIP_WIPE_DETAIL.format(count=count),
                     strings.CLIP_WIPE, self._wipe)

    def _wipe(self) -> None:
        def done(_result, error: BaseException | None) -> None:
            if error is not None:
                self.ctx.status(strings.CLIP_FAILED.format(error=error))
            else:
                self.ctx.status(strings.CLIP_WIPED)
            self.refresh()

        self.ctx.workers.submit(cb.WORKER, self.backend.wipe, done, key="wipe")


PAGE = ClipboardPage
