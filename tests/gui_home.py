"""The home tiles and the sidebar around them, in-process. Run by test_gui_window.py.

    python3 gui_home.py REPO STATE_DIR OUT.json

The caller isolates the environment (temporary HOME, private Xvfb and D-Bus,
no Wayland or Hyprland variables, logging stubs first in PATH). Nothing is
applied: the click below goes to a strip of its own, not to a tile.
Not collected by pytest (no test_ prefix): it needs the system's PyGObject.
"""

import json
import sys
import time
from pathlib import Path

sys.dont_write_bytecode = True
repo, state_dir, out_path = (Path(a) for a in sys.argv[1:4])
sys.path.insert(0, str(repo))

import gi  # noqa: E402

gi.require_version("Gtk", "4.0")
from gi.repository import Gio, GLib, Gtk  # noqa: E402

from settings_hub import registry  # noqa: E402
from settings_hub.history import History  # noqa: E402
from settings_hub.home import HOME, TILE_PAGES, Seg  # noqa: E402
from settings_hub.widgets.rows import Group  # noqa: E402
from settings_hub.window import Window  # noqa: E402
from settings_hub.workers import Workers  # noqa: E402


def spin(seconds: float) -> None:
    end = time.monotonic() + seconds
    ctx = GLib.MainContext.default()
    while time.monotonic() < end:
        ctx.iteration(False)


def snapshot() -> dict:
    return {
        "current": win.current,
        "child": win.stack.get_visible_child_name(),
        "sidebar": win.sidebar.get_visible(),
        # the shown page's own heading (the tiles have none)
        "title": (win.current != HOME
                  and win._page(win.current).hero_title.get_label() == registry.title(win.current)
                  and win._page(win.current).hero_title.get_mapped()),
    }


app = Gtk.Application(application_id="io.github.whyslab.SettingsHubTest",
                      flags=Gio.ApplicationFlags.NON_UNIQUE)
app.register(None)
win = Window(app, History(state_dir / "history.jsonl"), Workers(), state_dir, {})
win.open_page("")
spin(1.0)
r: dict = {"open": snapshot()}
r["focus_on_first_tile"] = win.get_focus() is win.home.tiles[0].top.get_first_child()
r["tiles"] = [t.page_id for t in win.home.tiles]
r["tile_pages"] = list(TILE_PAGES)
r["first_row_is_home"] = win.sidebar.list.get_row_at_index(0).page_id == HOME

win.home.entry.set_text("зв")  # typed on the tiles
spin(0.6)
r["typed"] = snapshot()
r["typed_home_entry"] = win.home.entry.get_text()
r["typed_sidebar_entry"] = win.sidebar.entry.get_text()
r["typed_focus_in_sidebar"] = win.sidebar.contains_focus(win.get_focus())
r["typed_searching"] = win.sidebar.searching

win.sidebar.clear_search()
spin(0.6)
r["cleared"] = snapshot()
focus = win.get_focus()
r["cleared_focus_in_home_search"] = focus is not None and (
    focus is win.home.entry or focus.is_ancestor(win.home.entry))

# A click on a strip button: the look stays, the button waits for the refresh.
picked: list[str] = []
seg = Seg([("a", "A"), ("b", "B")], picked.append)
seg.buttons["a"].set_active(True)
r["click_picked"] = picked
r["click_look_kept"] = seg.buttons["a"].get_active() is False
r["click_locked"] = not seg.buttons["a"].get_sensitive()
seg.show({"a"})  # the refresh
r["click_shown"] = seg.buttons["a"].get_active() and seg.buttons["a"].get_sensitive()

# The screen tile's own two switches, fed as its controller feeds them.
tile = win.home.all_tiles["screen-sleep"]
r["quick_before_known"] = tile.quick.get_sensitive()  # no screen-sleep here: locked
told: list = []


class FakeController:
    warm = True
    pending: dict = {}

    def is_warm(self):
        return self.warm

    def warm_light(self, on):
        told.append(["night", on])

    def caffeine_toggled(self, on):
        told.append(["awake", on])


real, tile.controller, tile.ok_state = tile.controller, FakeController(), True
tile.show("night.current_temp", 4000)
quick = tile.quick.buttons
r["quick_night_on"] = quick["night"].get_active() and quick["night"].get_sensitive()
r["quick_awake_unknown_locked"] = not quick["awake"].get_sensitive()
tile.show("caffeine", False)
r["quick_awake_off"] = quick["awake"].get_sensitive() and not quick["awake"].get_active()
quick["night"].set_active(False)  # a click
quick["awake"].set_active(True)
r["quick_told"] = told
tile.controller.pending = {"caffeine": 1}
tile.show("night.current_temp", 6500)  # an unrelated update while "awake" is being switched
r["quick_awake_stays_locked"] = not quick["awake"].get_sensitive()
r["tile_rereads"] = real._visible
tile.controller, tile.ok_state = real, False

win.show_page("sound")
spin(0.3)
r["page"] = snapshot()
r["tile_rereads_hidden"] = real._visible
spin(1.0)  # pactl (a stub) answers; the heading says what plays now
r["sound_summary"] = (win._page("sound").hero_summary.get_label()
                      if win._page("sound").hero_summary.get_visible() else "")

# Headphones connected on the network page show in its heading at once; an unknown
# Wi-Fi state (no nmcli) is left out rather than called "not connected".
from settings_hub.backends import bluez, network  # noqa: E402

npage = win._page("network")
npage.show_network(network.Network(wifi_on=None, bluetooth_on=True))
r["net_summary_before"] = npage.hero_summary.get_label()
npage.show_bluetooth(bluez.State("hci0", True, False, (
    bluez.Device("/d/1", "AA:BB", "G435", "audio-headphones", True, True),)), set(), False)
r["net_summary_bt"] = npage.hero_summary.get_label()

# A search result inside a folded group: the group opens and the row gets the focus.
wpage = win._page("windows")
folded = wpage.rows["group:auto_group"].get_ancestor(Group)
r["folded_at_first"] = not folded.expanded
win.show_page("windows", "group:auto_group")
spin(0.8)
r["folded_opened"] = folded.expanded
r["folded_row_focused"] = win.get_focus() is wpage.rows["group:auto_group"]
win.show_page("sound")
spin(0.3)
r["page_selected"] = win.sidebar.list.get_selected_row().page_id

# Up from the first page in the list moves onto "Home" but does not open it.
win.show_page("screen-sleep")
spin(0.2)
win.sidebar.list.get_selected_row().grab_focus()
win.sidebar.list.emit("move-cursor", Gtk.MovementStep.DISPLAY_LINES, -1, False, False)
spin(0.3)
r["up_from_first"] = snapshot()

win.sidebar.list.emit("row-activated", win.sidebar.list.get_row_at_index(0))  # "Home"
spin(0.3)
r["back"] = snapshot()

win.show_page("no-such-page")
spin(0.2)
r["unknown"] = snapshot()

r["history_groups"] = len(win.history.groups())  # before the settings change below
win.settings.set("behavior.start_page", "last")
win.show_page("power")
win.set_visible(False)  # unmap: remembers the page
spin(0.3)
win.current = None
r["last_page"] = win.start_page()
Path(out_path).write_text(json.dumps(r))
