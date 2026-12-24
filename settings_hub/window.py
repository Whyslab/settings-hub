"""The settings window: the home tiles, or sidebar + page, keys, show/hide.

The home screen (home.py) fills the window on its own; the sidebar shows up
once a page is open, or while the search shows results over the tiles.

The window is created once at startup and only ever hidden, never destroyed.
Keys (handled in the capture phase, before any child sees them):

    Ctrl+F      focus the search field
    Up/Down     move in the sidebar or between rows (Down leaves the search field)
    Enter       open the selected page or search result
    Tab         jump between the sidebar and the page (on the tiles: the next control)
    Esc         swallowed on press, hides the window on release
    Ctrl+Z      undo the last change (one history group); again: the one before it
    Ctrl+Shift+Z / Ctrl+Y   put back what Ctrl+Z reverted

While the Binds page captures a key combination, all of these step aside.

Esc hides on *release*: hiding on press would hand the still-held key to the
window underneath (Wayland passes held keys to the new focus owner).
"""

from __future__ import annotations

import json
import logging
import os
import re
import subprocess
import time
from pathlib import Path

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
gi.require_version("Pango", "1.0")
from gi.repository import Gdk, Gio, GLib, Gtk, Pango  # noqa: E402

from . import hypr, pages, registry, strings  # noqa: E402
from .binds.writer import WINDOW_CLASS, main_rule_match  # noqa: E402
from .history import ASK_WORKER, History, Result  # noqa: E402
from .home import HOME, Home  # noqa: E402
from .settings import Settings  # noqa: E402
from .widgets import keycapture  # noqa: E402
from .widgets.sidebar import Sidebar  # noqa: E402
from .workers import Workers  # noqa: E402

log = logging.getLogger(__name__)

WIDTH, HEIGHT = 920, 640
PREBUILD_AFTER_S = 20
PAGE_ROOM = 480  # a page narrower than this (at 11 pt) needs the names' room
STATUS_MS = 5000
TRANSITIONS = {
    "none": Gtk.StackTransitionType.NONE,
    "fade": Gtk.StackTransitionType.CROSSFADE,
    "slide": Gtk.StackTransitionType.SLIDE_LEFT_RIGHT,
}
CLASS_MATCH = r"class:^(settings-hub|io\.github\.whyslab\.SettingsHub)$"
FOCUS_COMMAND = hypr.dual_dispatch(
    f"hl.dsp.focus({{ window = {hypr.lua_str(CLASS_MATCH)} }})", "focuswindow", CLASS_MATCH)
CENTER_COMMAND = hypr.dual_dispatch(
    f"hl.dsp.window.center({{ window = {hypr.lua_str(CLASS_MATCH)} }})",
    "centerwindow")  # a .conf centers the active window only
# The window rule (float, center) is not enough: on the first open after login
# the window came up tiled or maximized (06.11.2026; the cause is not pinned
# down, the plugin manager was loading plugins at the time). So after every
# open the window puts itself back: floating, not maximized or fullscreen.
# Both are no-ops for a window that is already so.
# "enable", not "set": Hyprland 0.57.1 takes float's unknown action words as
# "toggle", so "set" un-floated the window the rule had already floated, and on
# a workspace with a window it came up as a narrow tile (09.11.2026).
FLOAT_COMMAND = hypr.dual_dispatch(
    f'hl.dsp.window.float({{ action = "enable", window = {hypr.lua_str(CLASS_MATCH)} }})',
    "setfloating", CLASS_MATCH)
# Lua only: a .conf has no per-window "leave fullscreen", and its dispatcher
# would hit whatever window is active; there the dispatch just fails.
UNFULLSCREEN_COMMAND = ["hyprctl", "dispatch",
                        "hl.dsp.window.fullscreen_state({ internal = 0, client = 0, "
                        f"window = {hypr.lua_str(CLASS_MATCH)} }})"]
# "Open full screen" on the General page: maximized (mode 1), the bar stays.
# Not the window's own maximize request: hyprland.lua suppresses that event for
# every window (kitty kept reopening maximized, 30.09.2026). Lua only, as above.
MAXIMIZE_COMMAND = ["hyprctl", "dispatch",
                    "hl.dsp.window.fullscreen_state({ internal = 1, client = 1, "
                    f"window = {hypr.lua_str(CLASS_MATCH)} }})"]
MAXIMIZED = 1  # Hyprland's fullscreen mode: 0 none, 1 maximized, 2 full screen
RESIZE_AFTER_MAP_MS = 60
RULE_TIMEOUT_S = 0.3  # it answers in ~8 ms; a stuck Hyprland must not freeze the window
SIZE_SLACK = 2  # px: Hyprland may round a logical size on a scaled monitor


SCREEN_COMMAND = ["hyprctl", "-j", "--batch",
                  "monitors ; getoption general:border_size ; "
                  "getoption plugin:hyprbars:bar_height"]
SCREEN_MARGIN = 4  # px left free above the title bar and below the window


def screen_room(answers: str) -> tuple[int, int] | None:
    """The largest window that fits between the desktop's bars, from
    SCREEN_COMMAND's answers; None when they cannot be read.

    Hyprland centers the window itself, not the window with the title bar that
    hyprbars draws above it, so the bar's height is kept free at both ends: with
    660 on a 720 px high screen the title bar lay under the panel (24.12.2026).
    """
    parts: list = []
    decoder = json.JSONDecoder()
    at = 0
    while found := re.search(r"[\[{]", answers[at:]):  # "no such option" is plain text
        at += found.start()
        try:
            part, at = decoder.raw_decode(answers, at)
        except ValueError:
            return None
        parts.append(part)
    try:
        monitors = parts[0]
        screen = next((m for m in monitors if m.get("focused")), monitors[0])
        width, height = screen["width"] / screen["scale"], screen["height"] / screen["scale"]
        if screen.get("transform", 0) % 2:  # turned on its side
            width, height = height, width
        left, top, right, bottom = screen["reserved"]
        edge = sum(int(p["int"]) for p in parts[1:])  # the border and the title bar
        side = int(parts[1]["int"]) if len(parts) > 1 else 0
        return (int(width - left - right - 2 * (side + SCREEN_MARGIN)),
                int(height - top - bottom - 2 * (edge + SCREEN_MARGIN)))
    except (LookupError, TypeError, ValueError, ZeroDivisionError, AttributeError):
        return None


def rule_code(width: int, height: int, maximized: bool) -> str:
    """The main window's rule with the size it is about to be shown at.

    The rule in settings-hub.lua has no size (it can be changed on the General
    page), and without one the window came up at a size of Hyprland's choosing
    (634x679 instead of 920x640) and only then was resized and re-centered,
    in the middle of its open animation: the window jumped (15.11.2026).

    Hyprland 0.57 does not replace a rule of the same name: it takes the
    match fields and *appends* the effects, the last size winning. So a few
    effects pile up per showing until the next config reload, which drops
    them and the size with them (game binds reload on leaving a game) --
    that is why it is sent before every showing (~8 ms), not once. Removing
    a field here does not remove it from the live rule before a reload.
    So `maximize` is always sent, false too: the last value wins.

    Maximized, the window still floats at this size underneath: un-maximizing
    it (SUPER+CTRL+Up) gives the size from the General page.
    """
    return (f'hl.window_rule({{ name = "settings-hub", match = {main_rule_match()}, '
            f'float = true, center = true, size = "{int(width)} {int(height)}", '
            f'maximize = {"true" if maximized else "false"} }})')


def needs_fix(clients_json: str, width: int, height: int, maximized: bool) -> bool:
    """Whether the main window is not as the rule should have put it: tiled,
    maximized or fullscreen, or of another size -- or, when it should be
    maximized, not maximized (its size is then Hyprland's). Unreadable = fix it; not
    there = hidden again already (Esc right after opening): leave it, a .conf
    "centerwindow" would move whatever window is active instead."""
    try:
        clients = json.loads(clients_json)
        ours = [c for c in clients if re.fullmatch(WINDOW_CLASS, c.get("class", ""))
                and c.get("initialTitle") == strings.APP_TITLE and not c.get("hidden")]
        if not ours:
            return False
        if len(ours) > 1:
            return True
        c = ours[0]
        if maximized:  # tiled too: un-maximizing must give the floating size
            return not c["floating"] or c.get("fullscreen", 0) != MAXIMIZED
        w, h = c["size"]
        return (not c["floating"] or c.get("fullscreen", 0) != 0
                or abs(w - width) > SIZE_SLACK or abs(h - height) > SIZE_SLACK)
    except (ValueError, KeyError, TypeError):
        return True


NETWORK_SETTLE_S = 6


def resize_command(width: int, height: int) -> list[str]:
    """A floating window gets its size from Hyprland, not from GTK's default size."""
    lua = (f"hl.dsp.window.resize({{ x = {int(width)}, y = {int(height)}, relative = false, "
           f"window = {hypr.lua_str(CLASS_MATCH)} }})")
    return hypr.dual_dispatch(lua, "resizewindowpixel",
                              f"exact {int(width)} {int(height)},{CLASS_MATCH}")


def text_scale() -> float:
    """How much larger than usual (11 pt, 96 dpi) the interface text is."""
    look = Gtk.Settings.get_default()
    if look is None:
        return 1.0
    font = Pango.FontDescription.from_string(look.props.gtk_font_name or "")
    size = font.get_size() / Pango.SCALE
    dpi = look.props.gtk_xft_dpi / 1024 if look.props.gtk_xft_dpi > 0 else 96
    if size <= 0:
        size = 11
    elif font.get_size_is_absolute():  # "Sans 14px": in pixels already
        size *= 72 / dpi
    return size / 11 * dpi / 96


class Window(Gtk.ApplicationWindow):
    def __init__(self, app: Gtk.Application, history: History, workers: Workers,
                 state_dir: Path, backends: dict | None = None,
                 settings: Settings | None = None) -> None:
        super().__init__(application=app, title=strings.APP_TITLE)
        self.settings = settings if settings is not None else Settings()
        # Before _initial_size: with "remember the size" on it reads window.json there.
        self.state_dir = state_dir
        self._room: tuple[int, int] | None = None  # see screen_room
        self.set_default_size(*self._initial_size())
        self.set_hide_on_close(True)
        self.set_decorated(False)
        self.history = history
        history.partial_prefix = strings.HISTORY_PARTIAL_PREFIX
        history.late_prefix = strings.HISTORY_LATE_PREFIX
        history.on_late = self._late_failure
        self.ctx = pages.Context(history, workers, self.show_status, self.undo_last,
                                 dict(backends or {}), self.settings, self.return_to,
                                 self.undo_group, self.redo_last,
                                 lambda target: self.show_page(*target.partition("#")[::2]))
        self._pages: dict[str, pages.Page] = {}
        self.current: str | None = None
        self._esc_armed = False
        self._status_source = 0
        self._reverting = False  # a revert waiting for a password

        self.sidebar = Sidebar(
            width=int(self.settings.get("appearance.sidebar_width")),
            search_limit=int(self.settings.get("behavior.search_limit")),
        )
        self.sidebar.connect("open", self._on_sidebar_open)

        self.stack = Gtk.Stack(vexpand=True, hexpand=True)
        self.stack.set_transition_type(self.transition())
        self.status = Gtk.Label(xalign=0, visible=False)
        self.status.add_css_class("sh-status")
        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, hexpand=True)
        content.add_css_class("sh-content")
        content.append(self.stack)
        content.append(self.status)
        self.home = Home(self.ctx, self.show_page, self._search_from_home)
        self.stack.add_named(self.home.widget, HOME)

        body = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
        body.append(self.sidebar)
        body.append(content)
        handle = Gtk.WindowHandle()  # drag the window by any empty area
        handle.set_child(body)
        self.set_child(handle)

        keys = Gtk.EventControllerKey()
        keys.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        keys.connect("key-pressed", self._on_key_pressed)
        keys.connect("key-released", self._on_key_released)
        self.add_controller(keys)
        self.connect("map", self._on_map)
        self.connect("realize", lambda *_: self.get_surface().connect(
            "layout", lambda _s, width, _h: self._fit(width)))
        look = Gtk.Settings.get_default()
        if look is not None:
            for name in ("gtk-font-name", "gtk-xft-dpi"):
                look.connect(f"notify::{name}", lambda *_: self._fit(self.get_width()))
        self.connect("unmap", self._on_unmap)

        self._prebuild_source = 0
        self.set_preload(int(self.settings.get("behavior.preload_s")))

    def set_preload(self, seconds: int) -> None:
        """Build the pages lazily, after this many seconds of an idle window."""
        if self._prebuild_source:
            GLib.source_remove(self._prebuild_source)
            self._prebuild_source = 0
        if int(seconds) > 0:
            self._prebuild_source = GLib.timeout_add_seconds(
                int(seconds), self._start_prebuild)

    def _fit(self, width: int) -> None:
        """The sidebar folds to icons when the page beside it would be cramped."""
        room = width - self.sidebar.width
        if width > 1:  # after this frame: a resize inside a resize is lost
            GLib.idle_add(self.sidebar.set_narrow, room < PAGE_ROOM * text_scale())

    # ---- settings helpers -----------------------------------------------

    def transition(self) -> Gtk.StackTransitionType:
        return TRANSITIONS.get(str(self.settings.get("appearance.transition")),
                               Gtk.StackTransitionType.NONE)

    def _state_file(self, name: str) -> Path:
        return self.state_dir / name

    def _initial_size(self) -> tuple[int, int]:
        """The remembered size, or the default one from the General page."""
        width = int(self.settings.get("appearance.window_width"))
        height = int(self.settings.get("appearance.window_height"))
        if not self.settings.get("appearance.remember_size"):
            return width, height
        try:
            raw = json.loads(self._state_file("window.json").read_text(encoding="utf-8"))
            return max(600, int(raw["width"])), max(400, int(raw["height"]))
        except (OSError, ValueError, KeyError, TypeError):
            return width, height

    def fitting_size(self) -> tuple[int, int]:
        """The initial size, no larger than the screen has room for."""
        width, height = self._initial_size()
        if self._room is None:
            return width, height
        return min(width, max(600, self._room[0])), min(height, max(400, self._room[1]))

    def _maximized(self) -> bool:
        return bool(self.settings.get("appearance.maximized"))

    def _on_unmap(self, _win) -> None:
        """Keep the last size and page (both only when the settings ask for it).

        Not the size of a maximized window: it would come back as a floating
        window the size of the whole screen once "full screen" is turned off.
        """
        try:
            self.state_dir.mkdir(parents=True, exist_ok=True)
            if self.settings.get("appearance.remember_size") and not self._maximized():
                size = self.get_width(), self.get_height()
                # Cut to this screen, not resized by the user: a larger screen
                # must get the remembered size back.
                if size != self.fitting_size() or size == self._initial_size():
                    self._state_file("window.json").write_text(
                        json.dumps({"width": size[0], "height": size[1]}) + "\n",
                        encoding="utf-8")
            if self.settings.get("behavior.start_page") == "last" and self.current:
                self._state_file("last-page").write_text(self.current + "\n",
                                                         encoding="utf-8")
        except OSError as exc:
            log.warning("state files: %s", exc)

    def last_page(self) -> str:
        """The page to open when the start page is "as last time"."""
        try:
            page_id = self._state_file("last-page").read_text(encoding="utf-8").strip()
        except OSError:
            return HOME
        return page_id if self.known(page_id) else HOME

    def start_page(self) -> str:
        chosen = str(self.settings.get("behavior.start_page"))
        if chosen == "last":
            return self.last_page()
        return chosen if self.known(chosen) else HOME

    @staticmethod
    def known(page_id: str) -> bool:
        return page_id == HOME or registry.get(page_id) is not None

    # ---- pages ----------------------------------------------------------

    def _page(self, page_id: str) -> pages.Page:
        page = self._pages.get(page_id)
        if page is None:
            page = pages.create(page_id, self.ctx)
            self._pages[page_id] = page
            self.stack.add_named(page.widget, page_id)
        return page

    def show_page(self, page_id: str = "", row_id: str = "") -> None:
        started = time.perf_counter()
        if not page_id:
            page_id = self.current or self.start_page()
        if not self.known(page_id):
            log.warning("unknown page %r, showing %s", page_id, HOME)
            page_id, row_id = HOME, ""
        changed = page_id != self.current
        self.current = page_id
        self.sidebar.select_page(page_id)
        self._show_sidebar()
        if page_id == HOME:
            self.stack.set_visible_child_name(HOME)
            if changed and self.get_mapped():
                self.home.refresh()
            return
        page = self._page(page_id)
        self.stack.set_visible_child_name(page_id)
        if changed and self.get_mapped():
            page.refresh()
        if row_id:
            GLib.idle_add(lambda: page.reveal(row_id) and False)
        if changed:
            log.info("page %s in %.1f ms", page_id, (time.perf_counter() - started) * 1000)

    def _on_sidebar_open(self, _sidebar, page_id: str, row_id: str) -> None:
        self.show_page(page_id, row_id)
        self._show_sidebar()  # a search ended over the tiles
        if not self.sidebar.get_visible():
            focus = self.get_focus()
            if focus is None or self.sidebar.contains_focus(focus):
                # The search was emptied: the next letters start a new one.
                self.home.entry.grab_focus()

    def _show_sidebar(self) -> None:
        """On the tiles the sidebar is hidden, unless it shows search results."""
        self.sidebar.set_visible(self.current != HOME or self.sidebar.searching
                                 or bool(self.sidebar.entry.get_text()))

    def _search_from_home(self, text: str) -> None:
        """Typed into the tiles' search field: the sidebar's search takes over."""
        self.sidebar.set_visible(True)
        self.sidebar.entry.set_text(self.sidebar.entry.get_text() + text)
        self.sidebar.entry.grab_focus()
        self.sidebar.entry.set_position(-1)  # no selection: the next letter adds

    def _start_prebuild(self) -> bool:
        self._prebuild_source = 0
        failed: set[str] = set()

        def step() -> bool:
            for info in registry.PAGES:
                if info.id in self._pages or info.id in failed:
                    continue
                try:
                    self._page(info.id)
                except Exception:
                    log.exception("prebuilding %s", info.id)
                    failed.add(info.id)  # opening it later shows the error again
                return True  # one page per idle slot
            return False

        GLib.idle_add(step, priority=GLib.PRIORITY_LOW)
        return False

    # ---- showing --------------------------------------------------------

    def open_page(self, page_id: str = "") -> None:
        """The `open` action: show the window on a page.

        Empty: the start page, but a window already on screen stays where it is.

        "page#row" also scrolls to that row and tints it, like a search result.
        """
        page_id, _, row_id = page_id.partition("#")
        was_visible = self.get_visible()
        if not page_id:
            page_id = (self.current if was_visible else "") or self.start_page()
        self.show_page(page_id, row_id)
        if not was_visible and os.environ.get("HYPRLAND_INSTANCE_SIGNATURE"):
            self._send_rule()
        self.present()
        if was_visible and not self.is_active() and os.environ.get("HYPRLAND_INSTANCE_SIGNATURE"):
            # With misc:focus_on_activate = 0, present() does not take focus
            # from another window; ask Hyprland directly.
            try:
                Gio.Subprocess.new(
                    FOCUS_COMMAND,
                    Gio.SubprocessFlags.STDOUT_SILENCE | Gio.SubprocessFlags.STDERR_SILENCE,
                )
            except GLib.Error as exc:
                log.warning("focuswindow: %s", exc.message)

    def _on_map(self, _win) -> None:
        try:
            self.state_dir.mkdir(parents=True, exist_ok=True)
            with (self.state_dir / "open.log").open("a", encoding="utf-8") as fh:
                fh.write(f"map {time.time_ns()} {self.current or ''}\n")
        except OSError as exc:
            log.warning("open.log: %s", exc)
        focus = self.get_focus()
        if self.current == HOME:
            if not self.sidebar.entry.get_text() and (
                    focus is None or self._in_search_field(focus)
                    or self.sidebar.contains_focus(focus)):
                self.home.focus_first()  # the search field is not focused on open
            self.home.refresh()
            self._show_sidebar()
        else:
            if focus is None or (self._in_search_field(focus)
                                 and not self.sidebar.entry.get_text()):
                self.sidebar.focus_list()  # like macOS: the search field is not focused on open
            page = self._pages.get(self.current or "")
            if page is not None:
                page.refresh()
        if os.environ.get("HYPRLAND_INSTANCE_SIGNATURE"):
            GLib.timeout_add(RESIZE_AFTER_MAP_MS, self._apply_size)

    def refit(self) -> None:
        """Put the shown window as the settings now say (full screen or not).

        The rule first, so a window mapped later gets the new state, then the
        check maximizes or floats the shown window in place. (Until 18.11.2026
        turning it on hid and showed the window again: HyprPanel's autoHide
        "fullscreen" hid the bar on any maximize. autoHide is "never" now --
        Hyprland hides the bar itself, only for real full screen.)
        """
        self._send_rule()
        self._apply_size()

    def _send_rule(self) -> None:
        """Give Hyprland the size before the window maps (see rule_code).

        Waits for the answer (~8 ms) so the rule is in place before present().
        A .conf Hyprland has no `eval`; there the check after the map fixes it.
        """
        try:
            self._room = screen_room(subprocess.run(
                SCREEN_COMMAND, capture_output=True, text=True,
                timeout=RULE_TIMEOUT_S).stdout) or self._room
        except (OSError, subprocess.SubprocessError) as exc:
            log.warning("screen size: %s", exc)  # the last known room stays
        try:
            done = subprocess.run(["hyprctl", "eval",
                                   rule_code(*self.fitting_size(), self._maximized())],
                                  capture_output=True, text=True, timeout=RULE_TIMEOUT_S)
            if done.stdout.strip() != "ok":
                log.info("window rule: %s", (done.stdout or done.stderr).strip()[:200])
        except (OSError, subprocess.SubprocessError) as exc:
            log.warning("window rule: %s", exc)

    def _apply_size(self) -> bool:
        """Floating, not maximized, the size the General page names, centered --
        or maximized, when the General page asks for full screen.

        Only when the window is not so already: the rule normally put it there,
        and resizing and centering it again in the middle of the open animation
        is what made the opening jerky. When it is needed, all four: GTK may
        not know that Hyprland tiled or maximized the window, and a window
        floated back gets a size of Hyprland's choosing.
        """
        width, height = self.fitting_size()
        maximized = self._maximized()
        try:
            process = Gio.Subprocess.new(
                ["hyprctl", "-j", "clients"],
                Gio.SubprocessFlags.STDOUT_PIPE | Gio.SubprocessFlags.STDERR_SILENCE)
        except GLib.Error as exc:
            log.warning("window state: %s", exc.message)
            process = None

        def fix() -> None:
            if maximized:  # floating first: floating a window takes its maximize away.
                # Size and center too: a .conf Hyprland cannot maximize (Lua only),
                # there the window at least keeps the General page's size.
                self._run_in_order([FLOAT_COMMAND, resize_command(width, height),
                                    CENTER_COMMAND, MAXIMIZE_COMMAND])
            else:
                self._run_in_order([FLOAT_COMMAND, UNFULLSCREEN_COMMAND,
                                    resize_command(width, height), CENTER_COMMAND])

        def read(proc, result) -> None:
            try:
                _ok, out, _err = proc.communicate_utf8_finish(result)
            except GLib.Error:
                out = ""
            if needs_fix(out or "", width, height, maximized):
                fix()

        if process is None:
            fix()
        else:
            process.communicate_utf8_async(None, None, read)
        return False

    def _run_in_order(self, commands: list[list[str]]) -> None:
        """One after the other: centering before the resize would leave it off center."""
        if not commands:
            return
        try:
            process = Gio.Subprocess.new(
                commands[0],
                Gio.SubprocessFlags.STDOUT_SILENCE | Gio.SubprocessFlags.STDERR_SILENCE,
            )
        except GLib.Error as exc:
            log.warning("window size: %s", exc.message)
            return
        process.wait_async(None, lambda *_: self._run_in_order(commands[1:]))

    # ---- status and undo ------------------------------------------------

    def show_status(self, text: str) -> None:
        self.status.set_label(text)
        self.status.set_visible(True)
        if self._status_source:
            GLib.source_remove(self._status_source)

        def clear() -> bool:
            self.status.set_visible(False)
            self._status_source = 0
            return False

        self._status_source = GLib.timeout_add(
            int(self.settings.get("appearance.status_ms")), clear)

    def return_to(self, group_id: str) -> None:
        """The History page's "return to this moment": undo everything after it."""
        try:
            plan = self.history.plan_return_to(group_id, strings.HISTORY_UNDO_PREFIX)
        except Exception as exc:
            log.exception("planning a return")
            self.show_status(strings.HISTORY_APPLY_FAILED.format(error=exc))
            return
        if plan is None:
            self.show_status(strings.HISTORY_NOTHING_LATER)
            return
        self._revert(plan)

    def undo_group(self, group_ids: list[str]) -> None:
        """Undo these groups, such as the ones a mode wrote ("Turn off")."""
        try:
            plan = self.history.plan_undo(group_ids, strings.HISTORY_UNDO_PREFIX)
        except Exception as exc:
            log.exception("planning a group undo")
            self.show_status(strings.HISTORY_APPLY_FAILED.format(error=exc))
            return
        self._revert(plan)

    def undo_last(self) -> None:
        try:
            plan = self.history.plan_undo_last(strings.HISTORY_UNDO_PREFIX)
        except Exception as exc:
            log.exception("planning undo")
            self.show_status(strings.HISTORY_APPLY_FAILED.format(error=exc))
            return
        if plan is None:
            self.show_status(strings.HISTORY_NOTHING_TO_UNDO)
            return
        self._revert(plan)

    def redo_last(self) -> None:
        """Ctrl+Shift+Z: put back what the last Ctrl+Z reverted."""
        try:
            plan = self.history.plan_redo_last(strings.HISTORY_REDO_PREFIX)
        except Exception as exc:
            log.exception("planning redo")
            self.show_status(strings.HISTORY_APPLY_FAILED.format(error=exc))
            return
        if plan is None:
            self.show_status(strings.HISTORY_NOTHING_TO_REDO)
            return
        self._revert(plan)

    def _revert(self, plan) -> None:
        if plan.missing:
            names = ", ".join(strings.BACKENDS.get(b, b) for b in plan.missing)
            self.show_status(strings.HISTORY_NO_APPLIER.format(backends=names))
            return
        if not plan.flagged:
            self._execute(plan, ())
            return
        listed = [f"• {g.label}" for g in plan.flagged[:5]]
        if len(plan.flagged) > 5:
            listed.append(strings.HISTORY_MORE.format(n=len(plan.flagged) - 5))
        dialog = Gtk.AlertDialog(
            message=strings.HISTORY_CONFLICT_TITLE,
            detail=strings.HISTORY_CONFLICT_BODY.format(groups="\n".join(listed)),
            buttons=[strings.HISTORY_CONFLICT_REVERT_ALL, strings.HISTORY_CONFLICT_SKIP,
                     strings.HISTORY_CONFLICT_CANCEL],
            cancel_button=2, default_button=0, modal=True,
        )

        def answered(dlg, result) -> None:
            try:
                choice = dlg.choose_finish(result)
            except GLib.Error:
                return
            if choice == 0:
                self._execute(plan, ())
            elif choice == 1:
                self._execute(plan, [g.id for g in plan.flagged])

        dialog.choose(self, None, answered)

    def _execute(self, plan, skip) -> None:
        if not self.history.asks_password(plan):
            self._executed(plan, self.history.execute(plan, skip))
            return
        # a system change: the password dialog may stay open for minutes, so
        # the window must keep answering meanwhile; one at a time
        if self._reverting:
            self.show_status(strings.HISTORY_BUSY)
            return
        self._reverting = True
        self.show_status(strings.HISTORY_ASKING)
        # the others first, here: some of them touch GTK
        quick = self.history.carry_out(plan, skip, slow=False)

        def done(result, error) -> None:
            self._reverting = False
            if error is not None:  # the password half failed as a whole: name its backends
                slow = sorted({k[0] for k in plan.targets
                               if getattr(self.history.applier(k[0]), "asks_password", False)})
                result = Result(errors={name: str(error) for name in slow or ["?"]},
                                skipped=quick.skipped)
            self._executed(plan, self.history.finish(plan, result, quick))

        try:
            self.ctx.workers.submit(ASK_WORKER,
                                    lambda: self.history.carry_out(plan, skip, slow=True), done)
        except RuntimeError:  # closing
            self._reverting = False
            self.history.finish(plan, quick)

    def _late_failure(self, backend: str, error: str) -> None:
        """A revert's queued write failed after it was counted done (History logged
        what is really there; Ctrl+Z tries again)."""
        self.show_status(strings.HISTORY_LATE_FAILED.format(
            error=f"{strings.BACKENDS.get(backend, backend)}: {error}"))
        self._refresh_page()

    def _executed(self, plan, result) -> None:
        if result.errors:
            detail = "; ".join(f"{strings.BACKENDS.get(b, b)}: {m}"
                               for b, m in result.errors.items())
            text = strings.HISTORY_PARTLY if result.applied else strings.HISTORY_APPLY_FAILED
            self.show_status(text.format(error=detail))
        elif result.applied:
            label = ", ".join(g.label for g in plan.groups if g.id not in result.skipped)
            done = (strings.HISTORY_REDONE if plan.link.startswith("redo:")
                    else strings.HISTORY_UNDONE)
            self.show_status(done.format(label=label))
        self._refresh_page()
        if "network" in result.applied:  # undo only starts the connection
            GLib.timeout_add_seconds(NETWORK_SETTLE_S, self._refresh_page)

    def _refresh_page(self) -> bool:
        if self.current == HOME:
            self.home.refresh()
            return False
        page = self._pages.get(self.current or "")
        if page is not None:
            page.refresh()
        return False

    # ---- keys -----------------------------------------------------------

    def _on_key_pressed(self, _ctl, keyval: int, code: int, state: Gdk.ModifierType) -> bool:
        if keycapture.is_capturing(self):
            self._esc_armed = False
            return False  # a key capture (Binds page) takes every key, Esc included
        ctrl = bool(state & Gdk.ModifierType.CONTROL_MASK)
        # Letters by the key's place on the first layout: in the Russian
        # layout Ctrl+F arrives as Ctrl+Cyrillic_a.
        letter = keycapture.hypr_key(keyval, code, self.get_display()) if ctrl else ""
        focus = self.get_focus()
        if keyval == Gdk.KEY_Escape:
            if self.sidebar.contains_focus(focus) and self.sidebar.clear_search():
                self._esc_armed = False
                return True
            if self.current == HOME and self.home.editing:  # out of the editor, not away
                self._esc_armed = False
                if not self.home.editor.clear_typing(focus):
                    self.home.edit(False)
                return True
            self._esc_armed = True
            return True  # swallowed; the window hides on release
        if letter == "F":
            if self.sidebar.get_visible():
                self.sidebar.focus_search()
            elif self.home.editing:
                self.home.editor.search.grab_focus()
            else:
                self.home.entry.grab_focus()
            return True
        if letter in ("Z", "Y"):
            # Any text field (search, password, number) undoes its own typing.
            if isinstance(focus, (Gtk.Text, Gtk.TextView)):
                return False
            if letter == "Y" or state & Gdk.ModifierType.SHIFT_MASK:
                self.redo_last()
            else:
                self.undo_last()
            return True
        if keyval in (Gdk.KEY_Tab, Gdk.KEY_ISO_Left_Tab, Gdk.KEY_KP_Tab):
            if not self.sidebar.get_visible():
                return False  # the tiles: plain focus order
            if self.current == HOME:
                if self.sidebar.contains_focus(focus):
                    self.home.focus_first()
                else:
                    self.sidebar.focus_list()
                return True
            if self.sidebar.contains_focus(focus):
                page = self._pages.get(self.current or "")
                if page is not None:
                    page.focus_first()
            else:
                self.sidebar.focus_list()
            return True
        if (keyval in (Gdk.KEY_Down, Gdk.KEY_KP_Down) and self._in_search_field(focus)
                and self.sidebar.contains_focus(focus)):
            self.sidebar.focus_list()
            return True
        return False

    def _on_key_released(self, _ctl, keyval: int, _code: int, _state) -> None:
        if keyval == Gdk.KEY_Escape and self._esc_armed:
            self._esc_armed = False
            self.set_visible(False)

    def _in_search_field(self, widget: Gtk.Widget | None) -> bool:
        while widget is not None:
            if widget is self.sidebar.entry or widget is self.home.entry:
                return True
            widget = widget.get_parent()
        return False
