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
from settings_hub.backends import audio as aud  # noqa: E402
from settings_hub.backends import network as net  # noqa: E402
from settings_hub.backends import power as pw  # noqa: E402
from settings_hub.controllers import attention  # noqa: E402
from settings_hub.history import History  # noqa: E402
from settings_hub.home import HOME, TILE_PAGES, Seg  # noqa: E402
from settings_hub.widgets.fold import Fold  # noqa: E402
from settings_hub.widgets.rows import Group, Row  # noqa: E402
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
asked: list = []


def fake_sources():  # the computer the tests run on must not show in them
    asked.append(1)
    return tuple(sources)


sources: list = []
attention.sources = fake_sources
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

# The strip over the tiles: what is said, where a click leads, gone when all is well.
home = win.home
opened: list = []
keep_open, home.open_page = home.open_page, lambda *where: opened.append(list(where))
note = attention.Note("backups", "state", "T", "D")
home.show_attention([note, attention.Note("system", "failed", "U")])
spin(0.3)
r["attention_shown"] = [b.get_mapped() for b in home.attention_buttons]
first = home.attention_buttons[0]
first.emit("clicked")
r["attention_opened"] = opened
home.show_attention([note, attention.Note("system", "failed", "U")])
r["attention_same_kept"] = home.attention_buttons[0] is first
home.show_attention([])
spin(0.2)
r["attention_gone"] = not home.attention.get_visible()
sources.append(lambda: [note])
home.look()
spin(0.4)
r["attention_looked"] = bool(asked) and home.attention.get_visible()
first = home.attention_buttons[0]
first.grab_focus()
home.show_attention([attention.Note("backups", "state", "T", "another detail")])
r["attention_focus_kept"] = (home.attention_buttons[0] is not first
                             and win.get_focus() is home.attention_buttons[0])
sources.clear()
home.settings.set("behavior.attention", False)
r["attention_off"] = not home.attention.get_visible()
home._looked([note], None)  # an answer that was on its way
r["attention_off_late"] = not home.attention.get_visible()
home.settings.set("behavior.attention", True)
home.open_page = keep_open

# Too narrow for four columns: two, and four again when there is room.
r["columns"] = [home.columns]
head = home.all_tiles["power"].top.get_first_child()
head.grab_focus()
win.set_default_size(700, 660)
spin(0.8)
r["focus_kept"] = [win.get_focus() is head]
adj = home.widget.get_hadjustment()
r["columns"].append(home.columns)
r["narrow_fits"] = adj.get_upper() <= adj.get_page_size() + 1
home._keyed["page", "wallpaper"].grab_focus()
win.set_default_size(1040, 660)
spin(0.8)
r["columns"].append(home.columns)
r["focus_kept"].append(win.get_focus() is home._keyed["page", "wallpaper"])
win.set_default_size(700, 660)  # widened while the editor covers the tiles
spin(0.8)
home.edit(True)
spin(0.3)
win.set_default_size(1040, 660)
spin(0.8)
home.edit(False)
spin(0.5)
r["columns"].append(home.columns)

# Sound, network, brightness: what is shown for what was read, and that only a
# person's move or click reaches the controller.
class Log:
    def __init__(self):
        self.calls = []

    def __getattr__(self, name):
        return lambda *args: self.calls.append([name, *args])


sound = home.all_tiles["sound"]
keep_ctl, sound.controller = sound.controller, Log()
speakers = aud.Device("spk", "G435 Wireless Gaming Headset Analog Stereo", 40, False)
mic = aud.Device("mic", "Mic", 70, True)
sound.show_audio(aud.Audio([speakers], [mic], "spk", "mic"))
on = {k: b.get_active() for k, b in sound.heard.buttons.items()}
r["sound_shown"] = [sound.value.get_label(), sound.device.get_label(), on,
                    sound.sub.get_visible(), sound.scale.get_value()]
r["sound_quiet"] = list(sound.controller.calls)
sound.heard.buttons["source"].set_active(True)
sound.heard.buttons["sink"].set_active(False)
sound.scale.set_value(55)
sound.show_audio(aud.Audio([speakers], [mic], "spk", "mic"))  # an older answer, mid-drag
r["sound_mid_drag"] = [sound.scale.get_value(), sound.value.get_label()]
spin(1.0)  # let go: it settles on its own
r["sound_calls"] = list(sound.controller.calls)
speakers = aud.Device("spk", "G435", 40, True)
sound.show_audio(aud.Audio([speakers], [], "spk", ""))
r["sound_muted"] = [sound.sub.get_visible(), sound.sub.get_label(),
                    sound.heard.buttons["source"].get_sensitive()]
repeat = aud.Device("spk.monitor", "Monitor", 100, False, monitor=True)
sound.show_audio(aud.Audio([speakers], [repeat], "spk", "spk.monitor"))
source = sound.heard.buttons["source"]
r["sound_monitor"] = [source.get_active(), source.get_sensitive()]
sound.show_audio(aud.Audio())
r["sound_none"] = [sound.scale.get_sensitive(), sound.sub.get_visible(),
                   sound.heard.buttons["sink"].get_sensitive()]
sound.controller = keep_ctl

power = home.all_tiles["power"]
keep_ctl, power.controller = power.controller, Log()
power.show_power(pw.Power(charge=31, status="Charging", brightness=50))
power.show_brightness(50)
r["power_shown"] = [power.light.get_label(), power.scale.get_value(),
                    power.scale.get_sensitive(), list(power.controller.calls)]
power.scale.set_value(0)  # never quite dark
power.scale.settle()
r["power_calls"] = list(power.controller.calls)
power.show_power(pw.Power(charge=None, brightness=None))
r["power_none"] = [power.scale.get_sensitive(), power.light.get_label()]
power.controller = keep_ctl

network = home.all_tiles["network"]
network.show_network(net.Network(wifi_on=True, wifi=[net.Wifi("Long name 9585", 72, "WPA2", True)],
                                 bluetooth_on=False))
r["net_on"] = [network.wifi_label.get_label(), network.wifi_about.get_label(),
               network.bt_label.get_label()]
network.show_network(net.Network(wifi_on=False, bluetooth_on=True))
r["net_off"] = [network.wifi_label.get_label(), network.wifi_about.get_label(),
                network.bt_label.get_label()]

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
off = [tile.bands[s].has_css_class("sh-step-off") for s in tile.STEPS]
for step, enabled in (("dim", True), ("lock", False)):
    tile.show(f"idle.{tile.profile}.{step}", {"enabled": enabled, "minutes": 5})
r["bands_off"] = [off, [tile.bands[s].has_css_class("sh-step-off") for s in tile.STEPS]]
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

# Half a screen (1280 / 2, less the gaps): only icons in the sidebar, every page fits.
win.show_page("sound", "")
win.set_default_size(1040, 660)
spin(0.6)
bar = win.sidebar
r["bar_wide"] = [bar.compact, bar.get_width()]
win.set_default_size(630, 660)
spin(0.8)
r["bar_narrow"] = [bar.compact, bar.entry.get_mapped()]
r["bar_narrow_width"] = bar.get_width()
r["bar_tooltip"] = bar.list.get_row_at_index(0).get_tooltip_text()
r["page_room"] = win.stack.get_width()
r["too_wide"] = []
for page in registry.PAGES:
    need = win._page(page.id)._box.measure(Gtk.Orientation.HORIZONTAL, -1)[0]
    if need > r["page_room"]:
        r["too_wide"].append([page.id, need])
bar.search_button.emit("clicked")
spin(0.4)
focus = win.get_focus()
r["bar_search"] = [bar.compact, focus is not None and focus.is_ancestor(bar.entry)]
bar._fold()  # looked at again: the field is in use though it is empty
r["bar_empty_in_use"] = bar.compact
bar.entry.set_text("зв")
spin(0.6)
bar.focus_list()  # down to the results: their names must stay
spin(0.3)
r["bar_results_open"] = [bar.compact, bar.contains_focus(win.get_focus())]
bar.entry.grab_focus()
r["bar_typed"] = [bar.compact, bar.searching]
bar.entry.emit("activate")  # Enter: the first result opens, the names fold away
spin(0.6)
r["bar_enter"] = [bar.compact, bar.searching, win.current]
bar.search_button.emit("clicked")
win._page("sound").focus_first()
spin(0.6)
r["bar_again"] = [bar.compact, bar.searching, bar.list.get_selected_row().page_id]
win.set_default_size(1040, 660)
spin(0.8)
r["bar_wide_again"] = [bar.compact, bar.get_width(),
                       bar.list.get_row_at_index(0).get_tooltip_text()]

# A large text in the same half: controls go under their text, still nothing is cut.
look = Gtk.Settings.get_default()
usual = look.props.gtk_font_name
look.props.gtk_font_name = "Sans 16.5"
win.set_default_size(630, 660)
spin(0.8)
r["too_wide_large"] = [
    page.id for page in registry.PAGES
    if win._page(page.id)._box.measure(Gtk.Orientation.HORIZONTAL, -1)[0] > win.stack.get_width()]
look.props.gtk_font_name = usual
spin(0.4)

# A row's control: beside the text, or under it; a button's row is a plain box (pages
# put a picture in front of it).
wide, tight = [], []
for width, seen in ((700, wide), (300, tight)):
    text = Gtk.Label(label="word " * 20, wrap=True, xalign=0)
    entry = Gtk.Entry(width_chars=20)
    row = Row("title", suffix=Gtk.Button())
    fold = Fold(text, entry)
    test = Gtk.Window(child=Gtk.Box(), default_width=width, default_height=300)
    test.get_child().append(fold)
    test.present()
    spin(0.4)
    ok, at = entry.compute_bounds(fold)
    ok, words = text.compute_bounds(fold)
    seen += [at.get_x() >= words.get_x() + words.get_width(),
             at.get_y() >= words.get_y() + words.get_height(),
             at.get_x() + at.get_width() <= fold.get_width()]
    least = [w.measure(Gtk.Orientation.HORIZONTAL, -1)[0] for w in (fold, text, entry)]
    seen.append(least[0] == max(least[1:]))
    test.destroy()
r["fold_wide"], r["fold_tight"] = wide, tight
r["button_row_is_a_box"] = isinstance(row.get_child(), Gtk.Box)

r["history_groups"] = len(win.history.groups())  # before the settings change below
win.settings.set("behavior.start_page", "last")
win.show_page("power")
win.set_visible(False)  # unmap: remembers the page
spin(0.3)
win.current = None
r["last_page"] = win.start_page()
Path(out_path).write_text(json.dumps(r))
