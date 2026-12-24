"""The home screen's tiles: each a view of the controller its page uses.

Split out of home.py, which builds the screen from them.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import GLib, Gtk, Pango  # noqa: E402

from . import modes as hub_modes  # noqa: E402
from . import registry, strings  # noqa: E402
from .backends import audio as aud  # noqa: E402
from .backends import devices as dev  # noqa: E402
from .backends import network as net  # noqa: E402
from .backends import power as pw  # noqa: E402
from .backends import screen_sleep as ss_backend  # noqa: E402
from .backends import themes as th  # noqa: E402
from .controllers import audio as audio_ctl  # noqa: E402
from .controllers import modes as modes_ctl  # noqa: E402
from .controllers import network as net_ctl  # noqa: E402
from .controllers import power as power_ctl  # noqa: E402
from .controllers import screen_sleep as ss_ctl  # noqa: E402
from .controllers import themes as themes_ctl  # noqa: E402
from .pages.power import BRIGHTNESS_SETTLE_MS, DEVICES_WORKER  # noqa: E402
from .pages.sound import VOLUME_SETTLE_MS  # noqa: E402
from .widgets.icons import icon, page_icon  # noqa: E402

if TYPE_CHECKING:
    from .home import Home

THEME_SWATCHES = 4
MODE_ICONS = {"work": "work", "game": "game-binds", "night": "screen-sleep", "travel": "travel"}
CLICK_LOCK_S = 5  # a picked button waits for the refresh, at most this long
SWATCH_W, SWATCH_H = 60, 64  # the smallest; they share the tile's width and height

def backend(ctx, name: str, make, register=None):
    """The window's backend of this name, made (and registered) if it has none."""
    found = ctx.backends.get(name)
    if found is None:
        found = make(ctx.workers)
        if register is not None:
            register(ctx.history, found)
        ctx.backends[name] = found
    return found


class Seg(Gtk.Box):
    """Joined toggle buttons; on_pick(value) runs only for a person's click."""

    def __init__(self, items: list[tuple[str, str]], on_pick, columns: int = 0,
                 icons: dict[str, str] | None = None) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=3)
        self.add_css_class("sh-seg")
        if icons:  # large buttons of their own, an icon over the name
            self.add_css_class("sh-seg-large")
            self.set_spacing(8)
        self.on_pick = on_pick
        self.buttons: dict[str, Gtk.ToggleButton] = {}
        self._quiet = False
        per_row = columns or len(items)
        line = None
        for index, (value, label) in enumerate(items):
            if index % per_row == 0:
                line = Gtk.Box(spacing=8 if icons else 3, homogeneous=True, vexpand=bool(icons))
                self.append(line)
            text = Gtk.Label(label=label, ellipsize=Pango.EllipsizeMode.END)
            button = Gtk.ToggleButton(child=text, hexpand=True, tooltip_text=label)
            if icons:
                face = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=5,
                               valign=Gtk.Align.CENTER)
                button.set_child(face)
                face.append(icon(icons[value], 20))
                face.append(text)
                button.update_property([Gtk.AccessibleProperty.LABEL], [label])
            button.connect("toggled", self._toggled, value)
            line.append(button)
            self.buttons[value] = button

    def show(self, active: set[str] | str | None) -> None:
        """What is on now; also unlocks every button (callers lock some again)."""
        chosen = {active} if isinstance(active, str) else set(active or ())
        self._quiet = True
        try:
            for value, button in self.buttons.items():
                button.set_active(value in chosen)
                button.set_sensitive(True)
        finally:
            self._quiet = False

    def _toggled(self, button: Gtk.ToggleButton, value: str) -> None:
        if self._quiet:
            return
        # A click must not change the look by itself: the refresh after the
        # change shows what is really on. Until then the button is locked, so
        # a second click cannot act on a stale state (a mode turned off and
        # straight back on); if no refresh comes, it unlocks on its own.
        self._quiet = True
        button.set_active(not button.get_active())
        self._quiet = False
        button.set_sensitive(False)
        GLib.timeout_add_seconds(CLICK_LOCK_S, lambda: button.set_sensitive(True) and False)
        self.on_pick(value)


class Level(Gtk.Scale):
    """A tile's slider: on_move(percent) while it moves, on_settle() when it rests."""

    def __init__(self, low: int, label: str, settle_ms: int, on_move, on_settle) -> None:
        super().__init__(orientation=Gtk.Orientation.HORIZONTAL,
                         adjustment=Gtk.Adjustment(lower=low, upper=100, step_increment=5,
                                                   page_increment=10))
        self.set_draw_value(False)
        self.set_round_digits(0)
        self.set_hexpand(True)
        self.set_sensitive(False)  # until the value is known
        self.update_property([Gtk.AccessibleProperty.LABEL], [label])
        self._settle_ms, self._on_move, self._on_settle = settle_ms, on_move, on_settle
        self._quiet = False
        self._source = 0
        self.connect("value-changed", self._moved)
        click = Gtk.GestureClick()
        click.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        click.connect("released", lambda *_: self.settle())
        self.add_controller(click)
        focus = Gtk.EventControllerFocus()
        focus.connect("leave", lambda *_: self.settle())
        self.add_controller(focus)
        # The home screen is the first thing seen: a wheel turned over the
        # slider must not change anything (the slider is dragged or keyed).
        wheel = Gtk.EventControllerScroll(flags=Gtk.EventControllerScrollFlags.BOTH_AXES)
        wheel.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        wheel.connect("scroll", lambda *_: True)
        self.add_controller(wheel)

    def show_percent(self, percent: int) -> None:
        """The value as read: not a person's move."""
        self._quiet = True
        try:
            self.set_value(min(100, percent))
        finally:
            self._quiet = False

    @property
    def moving(self) -> bool:
        """A person is moving it: a value read meanwhile is already old."""
        return bool(self._source)

    def _moved(self, _scale) -> None:
        if self._quiet:
            return
        self._on_move(int(round(self.get_value())))
        if self._source:
            GLib.source_remove(self._source)
        self._source = GLib.timeout_add(self._settle_ms, self._rested)

    def _rested(self) -> bool:
        self._source = 0
        self.settle()
        return False

    def settle(self) -> None:
        if self._source:
            GLib.source_remove(self._source)
            self._source = 0
        self._on_settle()


class Tile(Gtk.Box):
    page_id = ""

    def __init__(self, home: Home) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        self.home = home
        self.ctx = home.ctx
        self.add_css_class("sh-tile")
        top = Gtk.Box(spacing=10)
        head = Gtk.Button(hexpand=True)
        head.add_css_class("sh-tile-head")
        head.set_tooltip_text(strings.HOME_OPEN.format(title=registry.title(self.page_id)))
        head.connect("clicked", lambda *_: home.open_page(self.page_id, ""))
        inner = Gtk.Box(spacing=12)
        inner.append(page_icon(self.page_id, 30))
        texts = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, valign=Gtk.Align.CENTER,
                        hexpand=True)
        name = Gtk.Label(label=registry.title(self.page_id), xalign=0, wrap=True,
                         wrap_mode=Pango.WrapMode.WORD_CHAR, lines=2,
                         ellipsize=Pango.EllipsizeMode.END)
        name.add_css_class("sh-tile-title")
        texts.append(name)
        self.sub = Gtk.Label(xalign=0, ellipsize=Pango.EllipsizeMode.END, visible=False)
        self.sub.add_css_class("sh-dim")
        self.sub.add_css_class("sh-small-text")
        texts.append(self.sub)
        inner.append(texts)
        head.set_child(inner)
        top.append(head)
        self.top = top
        self.append(top)
        self.build()

    def set_sub(self, text: str) -> None:
        self.sub.set_label(text)
        self.sub.set_visible(bool(text))

    def big(self, text: str = "—") -> Gtk.Label:
        label = Gtk.Label(label=text, xalign=0, ellipsize=Pango.EllipsizeMode.END)
        label.add_css_class("sh-big")
        return label

    def dim(self, text: str = "") -> Gtk.Label:
        label = Gtk.Label(label=text, xalign=0, ellipsize=Pango.EllipsizeMode.END)
        label.add_css_class("sh-dim")
        label.add_css_class("sh-small-text")
        return label

    def spacer(self) -> None:
        self.append(Gtk.Box(vexpand=True))

    def status(self, text: str) -> None:
        self.ctx.status(text)

    def build(self) -> None:
        raise NotImplementedError

    def refresh(self) -> None:
        raise NotImplementedError


# ---- Screen and sleep ---------------------------------------------------------

class ScreenTile(Tile):
    page_id = "screen-sleep"
    STEPS = ("dim", "lock", "dpms")

    def build(self) -> None:
        self.backend = backend(self.ctx, ss_backend.BACKEND, ss_backend.Backend,
                               ss_backend.register)
        self.health = Gtk.Box(spacing=7, valign=Gtk.Align.CENTER)
        self.dot = Gtk.Box(valign=Gtk.Align.CENTER)
        self.dot.add_css_class("sh-dot")
        self.health_label = self.dim()
        self.health.append(self.dot)
        self.health.append(self.health_label)
        self.health.set_visible(False)
        self.top.append(self.health)

        numbers = Gtk.Box(spacing=4, homogeneous=True)
        self.bands: dict[str, Gtk.Box] = {}
        self.numbers: dict[str, Gtk.Label] = {}
        for step in self.STEPS:
            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
            band = Gtk.Box()  # the screen getting darker, step by step
            band.add_css_class("sh-step")
            band.add_css_class(f"sh-step-{step}")
            band.add_css_class("sh-step-off")  # until the minutes are known
            self.bands[step] = band
            box.append(band)
            value = Gtk.Label(label="—", xalign=0)
            value.add_css_class("sh-mid")
            box.append(value)
            box.append(self.dim(strings.HOME_STEPS[step]))
            numbers.append(box)
            self.numbers[step] = value
        self.append(numbers)
        self.spacer()
        # What is switched by hand most evenings, without opening the page.
        self.quick = Seg(list(strings.HOME_QUICK.items()), self._quick)
        self.append(self.quick)
        self.presets = Seg(list(strings.SS_PRESETS.items()), self._preset)
        self.append(self.presets)

        self.profile = "ac"
        self.probed = False  # the power source is known: presets go to the right set
        self.values: dict[str, dict] = {}
        self.ok_state = False
        self.awake: bool | None = None
        self.presets.set_sensitive(False)
        self.quick.set_sensitive(False)
        self.controller = ss_ctl.Controller(self.backend, self.ctx.history, self,
                                            settings=self.ctx.settings)
        # Left open for an hour, the tile follows the schedule like the page does.
        self.connect("map", lambda *_: self.controller.shown_again())
        self.connect("unmap", lambda *_: self.controller.set_visible(False))

    def refresh(self) -> None:
        self.controller.refresh()

    def _preset(self, preset_id: str) -> None:
        if self.ok_state and self.probed:
            self.controller.preset(self.profile, preset_id)

    def _quick(self, name: str) -> None:
        if not self.ok_state:
            return
        if name == "night":
            self.controller.warm_light(not self.controller.is_warm())
        else:
            self.controller.caffeine_toggled(not self.awake)

    def _show_quick(self) -> None:
        warm = self.controller.is_warm()
        on = {name for name, state in (("night", warm), ("awake", self.awake)) if state}
        self.quick.show(on)  # unlocks both; one that is not known yet is locked again
        self.quick.buttons["night"].set_sensitive(warm is not None)
        self.quick.buttons["awake"].set_sensitive(
            self.awake is not None and ss_backend.CAFFEINE_KEY not in self.controller.pending)
        self.quick.set_sensitive(self.ok_state)

    def _show_numbers(self) -> None:
        for step, label in self.numbers.items():
            value = self.values.get(f"idle.{self.profile}.{step}")
            if value is None or not value["enabled"]:
                self.bands[step].add_css_class("sh-step-off")
            else:
                self.bands[step].remove_css_class("sh-step-off")
            if value is None:
                label.set_label("—")
            elif value["enabled"]:
                label.set_label(f"{value['minutes']} {strings.SS_MINUTES}")
            else:
                label.set_label(strings.HOME_OFF)
        try:
            presets = self.backend.ss.common.PRESETS
        except Exception:  # screen-sleep not found: no preset is "on"
            presets = {}
        on = set()
        for preset_id, name in strings.SS_PRESETS.items():
            minutes = presets.get(name)
            if not minutes:
                continue
            same = True
            for step in ss_ctl.STEPS:
                value = self.values.get(f"idle.{self.profile}.{step}")
                if value is None:
                    same = False
                elif minutes[step] is None:
                    same = same and not value["enabled"]
                else:
                    same = same and value["enabled"] and value["minutes"] == minutes[step]
            if same:
                on.add(preset_id)
        self.presets.show(on)

    # the controller's view
    def show(self, key: str, value) -> None:
        if key.startswith("idle."):
            self.values[key] = value
            self._show_numbers()
        elif key == ss_backend.TEMP_KEY:
            self._show_quick()
        elif key == ss_backend.CAFFEINE_KEY:
            self.awake = value
            self._show_quick()

    def focused(self, _key: str) -> bool:
        return False

    def show_order(self, _profile: str, _bad: bool) -> None:
        pass

    def show_probe(self, probe: ss_backend.Probe) -> None:
        if probe.power in strings.SS_POWER_NAMES:
            self.profile = probe.power
            self.probed = True
            self.presets.set_sensitive(self.ok_state)
            self.set_sub(strings.HOME_NOW.format(power=strings.SS_POWER_NAMES[probe.power]))
            self._show_numbers()
        good = all(ok for ok, _msg in (probe.hyprsunset, probe.daemon)) and probe.hypridle
        self.dot.remove_css_class("ok" if not good else "bad")
        self.dot.add_css_class("ok" if good else "bad")
        self.health_label.set_label(strings.HOME_ALL_OK if good else strings.HOME_SOMETHING_DOWN)
        self.health.set_visible(True)

    def show_setup(self, state: str, _detail: str) -> None:
        self.ok_state = state == "ok"
        self.presets.set_sensitive(self.ok_state and self.probed)
        self._show_quick()
        if not self.ok_state:
            self.set_sub(strings.HOME_NOT_SET_UP)
            self.health.set_visible(False)


# ---- Sound ------------------------------------------------------------------

class SoundTile(Tile):
    page_id = "sound"

    def build(self) -> None:
        self.backend = backend(self.ctx, aud.BACKEND, aud.Backend, aud.register)
        self.value = self.big()
        self.append(self.value)
        self.device = self.dim()
        self.device.set_wrap(True)  # "G435 Wireless Gaming Headset ..." needs both lines
        self.device.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
        self.device.set_lines(2)
        self.append(self.device)
        self.spacer()
        self.scale = Level(0, strings.AUDIO_VOLUME, VOLUME_SETTLE_MS, self._moved,
                           lambda: self.controller.commit_volume("sink"))
        self.append(self.scale)
        self.heard = Seg([("sink", strings.HOME_SOUND_ON), ("source", strings.HOME_MIC_ON)],
                         self._pick)
        self.heard.set_sensitive(False)
        self.append(self.heard)
        self.current: dict[str, aud.Device | None] = {}
        self.controller = audio_ctl.Controller(self.backend, self.ctx.history, self)

    def refresh(self) -> None:
        self.controller.refresh()

    def _moved(self, percent: int) -> None:
        self.value.set_label(strings.AUDIO_PERCENT.format(percent=percent))
        self.controller.volume_moved("sink", percent)

    def _pick(self, kind: str) -> None:
        device = self.current.get(kind)
        if device is not None:
            self.controller.set_mute(kind, device.name, not device.mute)

    def _show_percent(self, percent: int) -> None:
        self.scale.show_percent(percent)
        self.value.set_label(strings.AUDIO_PERCENT.format(percent=percent))

    # the controller's view
    def show_audio(self, audio: aud.Audio) -> None:
        self.current = {kind: next((d for d in audio.devices(kind)
                                    if d.name == audio.default(kind)), None)
                        for kind in ("sink", "source")}
        source = self.current["source"]
        if source is not None and source.monitor:
            self.current["source"] = None  # no microphone: what the speakers play, repeated
        self.heard.set_sensitive(True)
        self.heard.show({kind for kind, d in self.current.items()
                         if d is not None and not d.mute})
        for kind, d in self.current.items():
            self.heard.buttons[kind].set_sensitive(d is not None)
        device = self.current["sink"]
        self.scale.set_sensitive(device is not None)
        self.set_sub(strings.AUDIO_MUTE if device is not None and device.mute else "")
        if device is None:
            self.value.set_label("—")
            self.device.set_label(strings.HOME_NO_SOUND)
            return
        if not self.scale.moving:
            self._show_percent(device.volume)
        self.device.set_label(device.description)
        self.device.set_tooltip_text(device.description)

    def show_volume(self, kind: str, percent: int) -> None:
        if kind == "sink":
            self._show_percent(percent)

    def show_apps(self, apps: list[aud.App], pending: set[str]) -> None:
        """The tile has no mixer: the programs are on the Sound page."""


# ---- Network and Bluetooth --------------------------------------------------

class NetworkTile(Tile):
    page_id = "network"

    def build(self) -> None:
        self.backend = backend(self.ctx, net.BACKEND, net.Backend, net.register)
        self.wifi_label, self.wifi_about = self._line()
        self.bt_label, self.bt_about = self._line()
        self.spacer()
        self.radios = Seg([("wifi", strings.NET_WIFI), ("bt", strings.NET_BLUETOOTH)],
                          self._pick)
        self.append(self.radios)
        self.info: net.Network | None = None
        self.controller = net_ctl.Controller(self.backend, self.ctx.history, self)

    def _line(self) -> tuple[Gtk.Label, Gtk.Label]:
        """What it is connected to, and below, smaller, how."""
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        name = Gtk.Label(label="—", xalign=0, ellipsize=Pango.EllipsizeMode.END)
        name.add_css_class("sh-line")
        about = self.dim()
        box.append(name)
        box.append(about)
        self.append(box)
        return name, about

    def refresh(self) -> None:
        self.controller.refresh()

    def _pick(self, which: str) -> None:
        if self.info is None:
            return
        if which == "bt":
            if self.info.bluetooth_on is not None:
                self.controller.set_bluetooth(not self.info.bluetooth_on)
            return
        if self.info.wifi_on is None:  # unknown (nmcli did not answer): do nothing
            return
        if not self.info.wifi_on:
            self.controller.set_wifi(True)
            return
        # It can be the only link, and Tailscale goes with it (as on the page).
        dialog = Gtk.AlertDialog(message=strings.NET_WIFI_OFF_ASK,
                                 detail=strings.NET_WIFI_OFF_DETAIL,
                                 buttons=[strings.NET_WIFI_OFF_OK,
                                          strings.HISTORY_CONFLICT_CANCEL],
                                 cancel_button=1, default_button=1, modal=True)

        def answered(dlg, result) -> None:
            try:
                choice = dlg.choose_finish(result)
            except GLib.Error:
                choice = 1
            if choice == 0:
                self.controller.set_wifi(False)

        dialog.choose(self.get_root(), None, answered)

    # the controller's view
    def show_network(self, info: net.Network) -> None:
        self.info = info
        current = next((w for w in info.wifi if w.in_use), None)
        about = strings.NET_WIFI
        if current is not None:
            name = current.ssid
            about = strings.HOME_WIFI_SIGNAL.format(percent=current.signal)
        elif info.wifi_on is False:
            name = strings.HOME_RADIO_OFF
        else:
            name = strings.HOME_NOT_CONNECTED
        self.wifi_label.set_label(name)
        self.wifi_label.set_tooltip_text(name)
        self.wifi_about.set_label(about)
        connected = [d.name for d in info.bluetooth if d.connected]
        if info.bluetooth_on and connected:
            name = ", ".join(connected)
        elif info.bluetooth_on:
            name = strings.HOME_BT_NOTHING
        else:
            name = strings.HOME_RADIO_OFF
        self.bt_label.set_label(name)
        self.bt_label.set_tooltip_text(name)
        self.bt_about.set_label(strings.NET_BLUETOOTH)
        on = set()
        if info.wifi_on:
            on.add("wifi")
        if info.bluetooth_on:
            on.add("bt")
        self.radios.show(on)
        self.radios.buttons["wifi"].set_sensitive(info.wifi_on is not None)
        self.radios.buttons["bt"].set_sensitive(info.bluetooth_on is not None)

    def refresh_later(self, seconds: int) -> None:
        GLib.timeout_add_seconds(seconds, lambda: self.refresh() and False)


# ---- Power and brightness ---------------------------------------------------

class PowerTile(Tile):
    page_id = "power"

    def build(self) -> None:
        self.backend = backend(self.ctx, pw.BACKEND, pw.Backend, pw.register)
        self.value = self.big()
        self.append(self.value)
        self.extra = self.dim()  # the mouse and the headphones
        self.extra.set_wrap(True)
        self.extra.set_ellipsize(Pango.EllipsizeMode.NONE)
        self.append(self.extra)
        self.spacer()
        self.light = self.dim()
        self.append(self.light)
        self.scale = Level(1, strings.POWER_BRIGHTNESS, BRIGHTNESS_SETTLE_MS, self._moved,
                           lambda: self.controller.commit_brightness())
        self.append(self.scale)
        self.devices: list[dev.Device] = []
        self.controller = power_ctl.Controller(self.backend, self.ctx.history, self)

    def refresh(self) -> None:
        self.controller.refresh()
        self.ctx.workers.submit(DEVICES_WORKER, dev.probe, self._devices_read, key="home")

    def _devices_read(self, devices, error: BaseException | None) -> None:
        self.devices = list(devices or []) if error is None else []
        self._show_extra()

    def _show_extra(self) -> None:
        parts = []
        for device in self.devices:
            if device.percent is not None:
                kind = strings.POWER_DEVICE_KINDS.get(device.kind, device.name)
                parts.append(strings.HOME_DEVICE.format(kind=kind, percent=device.percent))
        self.extra.set_label(", ".join(parts))
        self.extra.set_visible(bool(parts))

    def _moved(self, percent: int) -> None:
        self.light.set_label(strings.HOME_BRIGHTNESS.format(percent=percent))
        self.controller.brightness_moved(percent)

    # the controller's view
    def show_power(self, info: pw.Power) -> None:
        if info.charge is None:
            self.value.set_label(strings.POWER_NO_BATTERY)
            self.set_sub("")
        else:
            self.value.set_label(strings.POWER_PERCENT.format(percent=info.charge))
            self.set_sub(strings.POWER_STATES.get(info.status, info.status))
        known = info.brightness is not None
        self.scale.set_sensitive(known)
        if not known:  # brightnessctl did not answer, or a screen without a backlight
            self.light.set_label(strings.HOME_BRIGHTNESS_NONE)

    def show_brightness(self, percent: int) -> None:
        self.scale.show_percent(percent)
        self.light.set_label(strings.HOME_BRIGHTNESS.format(percent=percent))


# ---- Modes -------------------------------------------------------------------

class ModesTile(Tile):
    page_id = "modes"

    def build(self) -> None:
        self.modes = Seg([(m.id, strings.MODES[m.id][0]) for m in hub_modes.MODES],
                         self._pick, columns=2, icons=MODE_ICONS)
        self.modes.set_vexpand(True)
        for mode_id, button in self.modes.buttons.items():
            button.set_tooltip_text(strings.MODES[mode_id][1])
        self.append(self.modes)
        self._on_group: dict[str, list[str]] = {}
        self.controller = modes_ctl.Controller(self.ctx.history, self.ctx.workers, self)

    def refresh(self) -> None:
        self.controller.refresh()

    def _pick(self, mode_id: str) -> None:
        group_ids = self._on_group.pop(mode_id, None)
        if group_ids is None:
            self.controller.apply(mode_id)
        elif self.ctx.undo_group is not None:
            self.ctx.undo_group(group_ids)  # back to how it was before the mode

    # the controller's view
    def show_active(self, active: set[str]) -> None:
        groups = self.ctx.history.groups() if active else []
        self._on_group.clear()
        for mode_id in active:
            group_ids = hub_modes.groups_that_turned_on(
                hub_modes.BY_ID[mode_id], groups, strings.HISTORY_UNDO_PREFIX)
            if group_ids:
                self._on_group[mode_id] = group_ids
        self.modes.show(active)
        for mode_id, button in self.modes.buttons.items():
            # On by coincidence, without its History groups: nothing to go back to.
            button.set_sensitive(mode_id not in active or mode_id in self._on_group)


# ---- Themes -------------------------------------------------------------------

class ThemesTile(Tile):
    page_id = "themes"

    def build(self) -> None:
        self.backend = backend(self.ctx, th.BACKEND, th.Backend, th.register)
        self.set_sub(strings.HOME_THEMES_HINT)
        self.row = Gtk.Grid(column_spacing=10, row_spacing=6, column_homogeneous=True,
                            vexpand=True)  # pictures, names below: all pictures one height
        self.append(self.row)
        self.swatches: list[tuple[str, Gtk.ToggleButton]] = []
        self._quiet = False
        self.controller = themes_ctl.Controller(self.backend, self.ctx.history, self)

    def refresh(self) -> None:
        self.controller.refresh()

    def _clicked(self, button: Gtk.ToggleButton, theme_id: str) -> None:
        if self._quiet:
            return
        self._quiet = True
        button.set_active(not button.get_active())  # the refresh shows the result
        self._quiet = False
        self.controller.choose(theme_id)

    # the controller's view
    def show(self, themes: list[th.ThemeInfo], state: th.State) -> None:
        from .pages.themes import draw_preview  # its GTK page module, only for drawing

        self.set_sub(strings.HOME_THEMES_HINT)
        self.row.set_visible(True)
        shown = list(themes[:THEME_SWATCHES])
        active = next((t for t in themes if t.id == state.system), None)
        if active is not None and active not in shown and shown:
            shown[-1] = active
        if [t.id for t in shown] != [theme_id for theme_id, _b in self.swatches]:
            while (child := self.row.get_first_child()) is not None:
                self.row.remove(child)
            self.swatches = []
            for column, theme in enumerate(shown):
                area = Gtk.DrawingArea(content_width=SWATCH_W, content_height=SWATCH_H,
                                       hexpand=True, vexpand=True)
                area.set_draw_func(lambda _a, cr, w, h, t=theme: draw_preview(cr, w, h, t))
                button = Gtk.ToggleButton()
                button.add_css_class("sh-swatch")
                button.set_overflow(Gtk.Overflow.HIDDEN)
                button.set_child(area)
                button.set_tooltip_text(theme.name)
                button.update_property([Gtk.AccessibleProperty.LABEL], [theme.name])
                button.connect("toggled", self._clicked, theme.id)
                self.row.attach(button, column, 0, 1, 1)
                name = self.dim(theme.name)
                name.set_xalign(0.5)
                name.set_justify(Gtk.Justification.CENTER)
                name.set_wrap(True)  # whole names: their second word tells them apart
                name.set_lines(2)
                name.set_valign(Gtk.Align.START)
                self.row.attach(name, column, 1, 1, 1)
                self.swatches.append((theme.id, button))
        self._quiet = True
        try:
            for theme_id, button in self.swatches:
                button.set_active(theme_id == state.system)
        finally:
            self._quiet = False

    def show_missing(self, _detail: str) -> None:
        self.set_sub(strings.HOME_THEMES_MISSING)
        self.row.set_visible(False)

    def show_walls(self, _theme_id: str, _paths: list[str]) -> None:
        pass

    def busy(self, on: bool) -> None:
        self.row.set_sensitive(not on)

    def custom_saved(self) -> None:
        pass
