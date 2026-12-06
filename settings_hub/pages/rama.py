"""The «Рама» page: every variable of the shell.

What is shown comes from the shell's own description (settings-schema.json,
backends.rama_look): switches, numbers, colors and choices, in her groups. Values go to
~/.config/rama/settings.json; the shell watches the file, so a change shows at
once. Changes go to History (Ctrl+Z takes them back). "Move widgets" starts
the shell's edit mode; "Reset" puts every variable back to its default.
"""

from __future__ import annotations

from typing import Any

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import GLib, Gtk  # noqa: E402

from .. import strings  # noqa: E402
from ..backends import rama_look as rb  # noqa: E402
from ..variables import Var  # noqa: E402
from ..widgets import fields  # noqa: E402
from ..widgets.rows import Group, Row  # noqa: E402
from .base import Page  # noqa: E402


def _var(item: rb.Item) -> Var:
    kind = "str" if item.kind == "color" else item.kind
    return Var(option=item.key, kind=kind, default=item.default, lo=item.lo, hi=item.hi,
               step=item.step, page="rama", unit=item.unit,
               choices=tuple(v for v, _ in item.choices))


class RamaPage(Page):
    def build(self) -> None:
        self.backend = self.ctx.backends.get(rb.BACKEND) or rb.Backend(self.ctx.workers)
        self._writing = 0
        # Numbers: spin arrows clicked fast are one change, written 0.4 s after the last.
        self._pending: dict[str, tuple[Any, Any, int]] = {}  # key -> (before, value, timer)
        self.values: dict[str, Any] = {}
        self.banner = self.add_group(Group())
        self.banner_row = self.banner.add(Row(""))
        self.banner_row.title_label.add_css_class("sh-warning")
        self.controls: dict[str, fields.Control] = {}
        self.items = self.backend.items()
        for group in self.backend.groups():
            box = self.add_group(Group(group.title, group.note or None))
            for item in group.items:
                control = fields.make(_var(item), lambda v, k=item.key: self._changed(k, v),
                                      list(item.choices) or None)
                if item.kind == "color":
                    control.entry.set_placeholder_text(item.default or strings.RAMA_COLOR_THEME)
                    control.entry.set_width_chars(10)
                self.controls[item.key] = control
                self.rows[item.key] = box.add(Row(item.title, item.hint or None,
                                                  suffix=control.widget, row_id=item.key))
            if group.id == "desk":
                button = Gtk.Button(label=strings.RAMA_EDIT_BUTTON, valign=Gtk.Align.CENTER)
                button.connect("clicked", lambda *_: self._edit())
                self.edit_button = button
                self.rows["edit"] = box.add(Row(strings.RAMA_EDIT, strings.RAMA_EDIT_HINT,
                                                suffix=button, row_id="edit"))
        if not hasattr(self, "edit_button"):
            self.edit_button = Gtk.Button(label=strings.RAMA_EDIT_BUTTON)
        tail = self.add_group(Group())
        reset = Gtk.Button(label=strings.RAMA_RESET_BUTTON, valign=Gtk.Align.CENTER)
        reset.connect("clicked", lambda *_: self._reset())
        self.reset_button = reset
        self.rows["reset"] = tail.add(Row(strings.RAMA_RESET, strings.RAMA_RESET_HINT,
                                          suffix=reset, row_id="reset"))
        self.refresh()

    def refresh(self) -> None:
        if self._pending:  # a number is about to be written: do not show the old one
            return
        self.values = self.backend.values()
        ok = rb.installed()
        broken = self.backend.broken()
        empty = not self.controls
        self.banner.set_visible(not ok or broken or empty)
        if broken:
            text = strings.RAMA_BROKEN.format(path=self.backend.path)
        elif not ok:
            text = strings.RAMA_MISSING
        else:
            text = strings.RAMA_NO_SCHEMA
        self.banner_row.title_label.set_label(text)
        for key, control in self.controls.items():
            control.set(self.values.get(key, self.items[key].default))
            control.widget.set_sensitive(ok and not broken)
        self.edit_button.set_sensitive(ok and bool(self.values.get("widgets", True)))
        self.reset_button.set_sensitive(ok and not broken and not empty)

    def _changed(self, key: str, value: Any) -> None:
        item = self.items[key]
        before = self.values.get(key, item.default)
        try:
            value = self.backend.check(item, value)
        except ValueError as error:
            self.ctx.status(strings.RAMA_FAILED.format(error=error))
            self.controls[key].set(self._pending[key][1] if key in self._pending else before)
            return
        if item.kind == "color" and value == "":
            value = item.default
        if item.kind in ("int", "float"):
            first = self._pending.pop(key, None)
            if first is not None:
                GLib.source_remove(first[2])
                before = first[0]
            timer = GLib.timeout_add(400, self._flush, key)
            self._pending[key] = (before, value, timer)
            return
        self._write(key, before, value)

    def _flush(self, key: str) -> bool:
        before, value, _timer = self._pending.pop(key)
        self._write(key, before, value)
        if not self._pending and not self._writing:
            self.refresh()  # nothing written (back to the start): catch up on skipped refreshes
        return GLib.SOURCE_REMOVE

    def _write(self, key: str, before: Any, value: Any) -> None:
        item = self.items[key]
        if before == value:
            return
        self.values[key] = value
        self._writing += 1

        def done(_result, error: BaseException | None) -> None:
            self._writing -= 1
            if error is not None:
                self.ctx.status(strings.RAMA_FAILED.format(error=error))
                self.refresh()
                return
            self.ctx.history.record([(rb.BACKEND, key, item.title, before, value)])
            self.ctx.status(strings.RAMA_APPLIED.format(name=item.title))
            if not self._writing:  # a quick second change is still on its way: no flicker
                self.refresh()

        self.ctx.workers.submit(rb.WORKER, lambda: self.backend.write({key: value}), done,
                                key=object())

    def _reset(self) -> None:
        for _before, _value, timer in self._pending.values():  # reset wins over a typed number
            GLib.source_remove(timer)
        self._pending.clear()
        before = dict(self.values)

        def done(_result, error: BaseException | None) -> None:
            if error is not None:
                self.ctx.status(strings.RAMA_FAILED.format(error=error))
                self.refresh()
                return
            changed = [(rb.BACKEND, k, self.items[k].title, before[k], self.items[k].default)
                       for k in before if k in self.items and before[k] != self.items[k].default]
            if changed:
                self.ctx.history.record(changed)
            self.ctx.status(strings.RAMA_RESET_DONE)
            self.refresh()

        self.ctx.workers.submit(rb.WORKER, self.backend.reset_all, done, key=object())

    def _edit(self) -> None:
        def done(_result, error: BaseException | None) -> None:
            self.ctx.status(strings.RAMA_FAILED.format(error=error) if error
                            else strings.RAMA_EDIT_STARTED)

        self.ctx.workers.submit(rb.WORKER, self.backend.edit_widgets, done, key=object())


PAGE = RamaPage
