"""The «Рама» page: switch off the shell's effects one by one.

Each switch is a key of ~/.config/rama/settings.json (backends.rama_look);
the shell watches the file, so a change shows at once. Changes go to History
(Ctrl+Z takes them back). "Move widgets" starts the shell's edit mode.
"""

from __future__ import annotations

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import Gtk  # noqa: E402

from .. import strings  # noqa: E402
from ..backends import rama_look as rb  # noqa: E402
from ..widgets.rows import Group, Row  # noqa: E402
from .base import Page  # noqa: E402

GROUPS = (
    ("frame", ("glow", "flash", "timerLine", "batteryLine", "edgeTools")),
    ("desk", ("widgets",)),
    ("popups", ("toasts", "osd")),
    ("look", ("spring", "amber")),
)


class RamaPage(Page):
    def build(self) -> None:
        self.backend = self.ctx.backends.get(rb.BACKEND) or rb.Backend(self.ctx.workers)
        self._quiet = False
        self._writing = 0
        self.values: dict[str, bool] = {}
        self.banner = self.add_group(Group())
        self.banner_row = self.banner.add(Row(""))
        self.banner_row.title_label.add_css_class("sh-warning")
        self.switches: dict[str, Gtk.Switch] = {}
        for group_id, keys in GROUPS:
            group = self.add_group(Group(strings.RAMA_GROUPS[group_id]))
            for key in keys:
                title, hint = strings.RAMA_SWITCHES[key]
                switch = Gtk.Switch(valign=Gtk.Align.CENTER)
                switch.connect("notify::active",
                               lambda sw, _p, k=key: self._changed(k, sw.get_active()))
                self.switches[key] = switch
                self.rows[key] = group.add(Row(title, hint, suffix=switch, row_id=key))
            if group_id == "desk":
                button = Gtk.Button(label=strings.RAMA_EDIT_BUTTON, valign=Gtk.Align.CENTER)
                button.connect("clicked", lambda *_: self._edit())
                self.edit_button = button
                self.rows["edit"] = group.add(Row(strings.RAMA_EDIT, strings.RAMA_EDIT_HINT,
                                                  suffix=button, row_id="edit"))
        self.refresh()

    def refresh(self) -> None:
        self.values = self.backend.values()
        ok = rb.installed()
        broken = self.backend.broken()
        self.banner.set_visible(not ok or broken)
        self.banner_row.title_label.set_label(
            strings.RAMA_BROKEN.format(path=self.backend.path) if broken else strings.RAMA_MISSING)
        self._quiet = True
        try:
            for key, switch in self.switches.items():
                switch.set_active(self.values.get(key, True))
                switch.set_sensitive(ok and not broken)
        finally:
            self._quiet = False
        self.edit_button.set_sensitive(ok and self.values.get("widgets", True))

    def _changed(self, key: str, on: bool) -> None:
        if self._quiet:
            return
        before = self.values.get(key, True)
        if before == on:
            return
        self.values[key] = on
        self._writing += 1

        def done(_result, error: BaseException | None) -> None:
            self._writing -= 1
            if error is not None:
                self.ctx.status(strings.RAMA_FAILED.format(error=error))
                self.refresh()
                return
            label = strings.RAMA_SWITCHES[key][0]
            self.ctx.history.record([(rb.BACKEND, key, label, before, on)])
            self.ctx.status(strings.RAMA_APPLIED.format(name=label))
            if not self._writing:  # a quick second toggle is still on its way: no flicker
                self.refresh()

        self.ctx.workers.submit(rb.WORKER, lambda: self.backend.write({key: on}), done,
                                key=object())

    def _edit(self) -> None:
        def done(_result, error: BaseException | None) -> None:
            self.ctx.status(strings.RAMA_FAILED.format(error=error) if error
                            else strings.RAMA_EDIT_STARTED)

        self.ctx.workers.submit(rb.WORKER, self.backend.edit_widgets, done, key=object())


PAGE = RamaPage
