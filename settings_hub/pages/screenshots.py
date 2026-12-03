"""The "Screenshots" page: what the Print keys do and where the pictures go.

The keys run bin/settings-shot (settings_hub/shot.py), which reads the options
on every press, so a change counts from the next screenshot. Every change is
one History entry (Ctrl+Z undoes it).
"""

from __future__ import annotations

import subprocess
from collections import Counter
from typing import Any

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Pango", "1.0")
from gi.repository import Gio, GLib, Gtk, Pango  # noqa: E402

from .. import shot, strings  # noqa: E402
from ..backends import screenshots as sb  # noqa: E402
from ..backends import updates as upd  # noqa: E402
from ..widgets.rows import Group, Row  # noqa: E402
from .base import Page  # noqa: E402

OWN = "\x00own"  # the name drop-down's "own template" item


def keycaps(text: str) -> Gtk.Label:
    label = Gtk.Label(label=text, valign=Gtk.Align.CENTER)
    label.add_css_class("sh-keys")
    return label


class ScreenshotsPage(Page):
    def build(self) -> None:
        backend = self.ctx.backends.get(sb.BACKEND)
        if backend is None:
            backend = sb.Backend(self.ctx.workers)
            sb.register(self.ctx.history, backend)
            self.ctx.backends[sb.BACKEND] = backend
        self.backend = backend
        self.info: sb.Info | None = None
        self._quiet = False
        self._pending: Counter[str] = Counter()  # key -> writes not done yet
        self._custom_open = False  # "own template" picked, Enter not pressed yet
        titles = {k: v[0] for k, v in strings.PAGES["screenshots"]["rows"].items()}

        self.banner = self.add_group(Group())
        self.banner_row = self.banner.add(Row(""))
        self.banner_row.title_label.add_css_class("sh-warning")
        self.banner.set_visible(False)

        keys = self.add_group(Group(strings.SHOT_KEYS_GROUP, strings.SHOT_KEYS_NOTE))
        self.rows["keys"] = keys.add(Row(strings.SHOT_KEY_AREA, strings.SHOT_KEY_AREA_HINT,
                                         suffix=keycaps("Super + Shift + S"), row_id="keys"))
        keys.add(Row(strings.SHOT_KEY_SCREEN, suffix=keycaps("Print")))
        keys.add(Row(strings.SHOT_KEY_WINDOW, suffix=keycaps("Alt + Print")))

        save = self.add_group(Group(strings.SHOT_SAVE_GROUP))
        self.folder_label = Gtk.Label(xalign=1, ellipsize=Pango.EllipsizeMode.MIDDLE,
                                      max_width_chars=28, valign=Gtk.Align.CENTER)
        self.folder_label.add_css_class("sh-dim")
        pick = Gtk.Button(label=strings.SHOT_FOLDER_PICK, valign=Gtk.Align.CENTER)
        pick.connect("clicked", lambda *_: self._pick_folder())
        opener = Gtk.Button(label=strings.SHOT_FOLDER_OPEN, valign=Gtk.Align.CENTER)
        opener.connect("clicked", lambda *_: self._open_folder())
        box = Gtk.Box(spacing=8)
        for w in (self.folder_label, opener, pick):
            box.append(w)
        self.rows["folder"] = save.add(Row(titles["folder"], suffix=box, row_id="folder"))

        self.names = [value for value, _label in strings.SHOT_NAME_PRESETS]
        labels = [label for _value, label in strings.SHOT_NAME_PRESETS] + [strings.SHOT_NAME_OWN]
        self.name_dropdown = Gtk.DropDown.new_from_strings(labels)
        self.name_dropdown.set_valign(Gtk.Align.CENTER)
        self.name_dropdown.connect("notify::selected", lambda *_: self._name_picked())
        self.rows["name"] = self.name_row = save.add(Row(titles["name"], "",
                                                         suffix=self.name_dropdown,
                                                         row_id="name"))
        self.name_entry = Gtk.Entry(hexpand=True)
        self.name_entry.set_placeholder_text(shot.NAME_DEFAULT)
        self.name_entry.connect("activate", lambda *_: self._name_entered())
        self.name_entry.connect("changed", lambda *_: self._show_example(
            self.name_entry.get_text()))
        self.entry_row = save.add(Row(strings.SHOT_NAME_OWN, strings.SHOT_NAME_ENTRY_HINT,
                                      below=self.name_entry))
        self.entry_row.set_visible(False)

        after = self.add_group(Group(strings.SHOT_AFTER_GROUP))
        self.switches: dict[str, Gtk.Switch] = {}
        for key, title, hint in (("copy", strings.SHOT_COPY, strings.SHOT_COPY_HINT),
                                 ("notify", strings.SHOT_NOTIFY, strings.SHOT_NOTIFY_HINT)):
            switch = Gtk.Switch(valign=Gtk.Align.CENTER)
            switch.connect("notify::active",
                           lambda sw, _p, k=key: self._changed(k, sw.get_active()))
            self.switches[key] = switch
            self.rows[key] = after.add(Row(title, hint, suffix=switch, row_id=key))

        self.editors = list(shot.EDITORS)
        self.editor_dropdown = Gtk.DropDown.new_from_strings(
            [strings.SHOT_EDITOR_NONE if not e else e.capitalize() for e in self.editors])
        self.editor_dropdown.set_valign(Gtk.Align.CENTER)
        self.editor_dropdown.connect("notify::selected", lambda *_: self._editor_picked())
        self.install_button = Gtk.Button(label=strings.SHOT_INSTALL, valign=Gtk.Align.CENTER)
        self.install_button.connect("clicked", lambda *_: self._install())
        self.install_button.set_visible(False)
        box = Gtk.Box(spacing=8)
        box.append(self.install_button)
        box.append(self.editor_dropdown)
        self.rows["editor"] = self.editor_row = after.add(Row(
            titles["editor"], strings.SHOT_EDITOR_HINT, suffix=box, row_id="editor"))

        self.delays = list(shot.DELAYS)
        self.delay_dropdown = Gtk.DropDown.new_from_strings(
            [strings.SHOT_DELAY_NONE if not d else strings.SHOT_DELAY_S.format(n=d)
             for d in self.delays])
        self.delay_dropdown.set_valign(Gtk.Align.CENTER)
        self.delay_dropdown.connect("notify::selected", lambda *_: self._delay_picked())
        self.rows["delay"] = after.add(Row(titles["delay"], strings.SHOT_DELAY_HINT,
                                           suffix=self.delay_dropdown, row_id="delay"))

    # ---- page protocol --------------------------------------------------

    def refresh(self) -> None:
        self.ctx.workers.submit(sb.WORKER, self.backend.probe, self._show, key="probe")

    def _show(self, info: sb.Info | None, error: BaseException | None) -> None:
        if error is not None or info is None:
            self.ctx.status(strings.SHOT_READ_FAILED.format(error=error))
            return
        self.info = info
        missing = [t for t, ok in info.tools.items() if not ok]
        if info.broken:
            self.banner_row.title_label.set_label(
                strings.SHOT_BROKEN.format(path=self.backend.path))
        elif missing:
            self.banner_row.title_label.set_label(
                strings.SHOT_MISSING_TOOLS.format(names=", ".join(missing)))
        self.banner.set_visible(info.broken or bool(missing))
        values = info.values
        self._quiet = True
        try:
            self.folder_label.set_label(info.folder)
            self.folder_label.set_tooltip_text(info.folder)
            if "name" not in self._pending and not self._custom_open:
                name = values["name"]
                if name in self.names:
                    self.name_dropdown.set_selected(self.names.index(name))
                    self.entry_row.set_visible(False)
                else:
                    self.name_dropdown.set_selected(len(self.names))
                    self.entry_row.set_visible(True)
                    self.name_entry.set_text(name)
                self._show_example(name)
            for key, switch in self.switches.items():
                if key not in self._pending:
                    switch.set_active(bool(values[key]))
            if "editor" not in self._pending:
                self.editor_dropdown.set_selected(self.editors.index(values["editor"]))
            if "delay" not in self._pending:
                self.delay_dropdown.set_selected(self.delays.index(values["delay"]))
        finally:
            self._quiet = False
        self._show_editor_state()
        # a broken file is never overwritten: nothing to change until it is fixed
        for row_id in ("folder", "name", "copy", "notify", "editor", "delay"):
            self.rows[row_id].set_sensitive(not info.broken)

    def _show_example(self, template: str) -> None:
        name = shot.file_name(template or shot.NAME_DEFAULT)
        self.name_row.subtitle_label.set_label(strings.SHOT_NAME_EXAMPLE.format(name=name))
        self.name_row.subtitle_label.set_visible(True)

    def _show_editor_state(self) -> None:
        editor = self._selected_editor()
        missing = bool(editor) and self.info is not None and not self.info.editors.get(editor)
        self.install_button.set_visible(missing)
        hint = (strings.SHOT_EDITOR_MISSING.format(name=editor.capitalize()) if missing
                else strings.SHOT_EDITOR_HINT)
        self.editor_row.subtitle_label.set_label(hint)
        if missing:
            self.editor_row.subtitle_label.add_css_class("sh-warning")
        else:
            self.editor_row.subtitle_label.remove_css_class("sh-warning")

    def _selected_editor(self) -> str:
        index = self.editor_dropdown.get_selected()
        return self.editors[index] if 0 <= index < len(self.editors) else ""

    # ---- changes --------------------------------------------------------

    def _name_picked(self) -> None:
        if self._quiet:
            return
        index = self.name_dropdown.get_selected()
        if index >= len(self.names):  # own template: wait for Enter in the field
            self.entry_row.set_visible(True)
            self._custom_open = True  # a refresh while typing must not reset the field
            current = self.info.values["name"] if self.info else shot.NAME_DEFAULT
            self.name_entry.set_text(current)
            self.name_entry.grab_focus()
            return
        self._custom_open = False
        self.entry_row.set_visible(False)
        self._changed("name", self.names[index])

    def _name_entered(self) -> None:
        text = self.name_entry.get_text().strip()
        try:
            shot.clean("name", text)
        except ValueError:
            self.ctx.status(strings.SHOT_BAD_NAME)
            return
        root = self.name_entry.get_root()
        if root is not None:
            root.set_focus(None)  # applied: Ctrl+Z now undoes it, not the typing
        self._custom_open = False
        self._changed("name", text)

    def _editor_picked(self) -> None:
        self._show_editor_state()
        if not self._quiet:
            self._changed("editor", self._selected_editor())

    def _delay_picked(self) -> None:
        if self._quiet:
            return
        index = self.delay_dropdown.get_selected()
        if 0 <= index < len(self.delays):
            self._changed("delay", self.delays[index])

    def _changed(self, key: str, value: Any) -> None:
        if self._quiet or self.info is None:
            return
        before = self.info.values.get(key)
        if before == value:
            return
        self._pending[key] += 1
        self.info.values[key] = value  # a quick second change starts from this

        def done(_result, error: BaseException | None) -> None:
            self._pending[key] -= 1
            if self._pending[key] <= 0:
                del self._pending[key]
            if error is not None:
                self.ctx.status(strings.SHOT_SAVE_FAILED.format(error=error))
                self.refresh()
                return
            label = strings.SHOT_LABELS[key]
            self.ctx.history.record([(sb.BACKEND, key, label, before, value)])
            self.ctx.status(strings.SHOT_APPLIED.format(name=label))
            self.refresh()

        # a key of its own: a replaced job would lose its History entry (0 -> 3 -> 5
        # would undo to 3); the worker still runs them one after another
        self.ctx.workers.submit(sb.WORKER, lambda: self.backend.write({key: value}), done,
                                key=object())

    # ---- folder ----------------------------------------------------------

    def _pick_folder(self) -> None:
        dialog = Gtk.FileDialog(title=strings.SHOT_FOLDER_TITLE, modal=True)
        if self.info is not None:
            dialog.set_initial_folder(Gio.File.new_for_path(self.info.folder))

        def chosen(dlg, result) -> None:
            try:
                folder = dlg.select_folder_finish(result)
            except GLib.Error:
                return  # cancelled
            path = folder.get_path() if folder is not None else None
            if path:
                default = shot.default_folder()
                self._changed("folder", "" if path == default else path)

        dialog.select_folder(self.widget.get_root(), None, chosen)

    def _open_folder(self) -> None:
        if self.info is None:
            return
        folder = Gio.File.new_for_path(self.info.folder)
        launcher = Gtk.FileLauncher.new(folder)
        launcher.launch(self.widget.get_root(), None, self._launched)

    def _launched(self, launcher, result) -> None:
        try:
            launcher.launch_finish(result)
        except GLib.Error as exc:
            self.ctx.status(strings.SHOT_SAVE_FAILED.format(error=exc.message))

    # ---- editor install -------------------------------------------------

    def _install(self) -> None:
        editor = self._selected_editor()
        command = sb.INSTALL.get(editor)
        if not command:
            return
        argv = upd.terminal_command(command, strings.SHOT_INSTALL_TITLE.format(name=editor),
                                    strings.UPD_TERMINAL_DONE)
        if argv is None:
            self.ctx.status(strings.UPD_TERMINAL_FAILED.format(error="kitty"))
            return
        try:
            subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL, start_new_session=True)
        except OSError as exc:
            self.ctx.status(strings.UPD_TERMINAL_FAILED.format(error=exc))
            return
        self.ctx.status(strings.UPD_TERMINAL_OPENED)  # the next show sees it installed


PAGE = ScreenshotsPage
