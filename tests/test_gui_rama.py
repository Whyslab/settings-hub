"""The «Рама» page in the real window (gui_rama.py on Xvfb)."""

import json
import os
import subprocess

import pytest
from conftest import ROOT
from test_gui import BUS, xvfb  # noqa: F401 -- the fixture is used by name


@pytest.mark.live
def test_rama_page_in_the_window(tmp_path, xvfb):  # noqa: F811
    home = tmp_path / "home"
    state = home / ".local" / "state" / "settings-hub"
    state.mkdir(parents=True)
    conf = home / ".config"
    (conf / "rama").mkdir(parents=True)
    (conf / "rama" / "settings.json").write_text(json.dumps({"flash": False, "keep": "me"}))
    # «Рама» installed: her shell file and the wrapper.
    shell = home / ".local" / "share" / "rama" / "shell"
    shell.mkdir(parents=True)
    (shell / "shell.qml").write_text("")
    (shell / "settings-schema.json").write_text(json.dumps({"groups": [
        {"id": "frame", "title": "Рама экрана", "items": [
            {"key": "glow", "kind": "bool", "default": True, "title": "Свечение", "hint": "h"},
            {"key": "flash", "kind": "bool", "default": True, "title": "Блик"},
            {"key": "frame", "kind": "int", "default": 6, "lo": 0, "hi": 20, "unit": "px",
             "title": "Толщина рамы"}]},
        {"id": "colors", "title": "Цвета", "note": "Пусто — от темы.", "items": [
            {"key": "color.bg", "kind": "color", "default": "", "title": "Рама и панели"}]},
        {"id": "motion", "title": "Движение", "items": [
            {"key": "spring", "kind": "bool", "default": True, "title": "Пружинистые панели"},
            {"key": "toastsSide", "kind": "choice", "default": "right-bottom",
             "title": "Откуда выезжают уведомления",
             "choices": [["right-bottom", "Справа внизу"], ["right-top", "Справа вверху"],
                         ["top", "Сверху по центру"]]}]},
        {"id": "desk", "title": "Стол", "items": [
            {"key": "widgets", "kind": "bool", "default": True, "title": "Виджеты"}]}]},
        ensure_ascii=False))
    stubs = tmp_path / "stubs"
    stubs.mkdir()
    for name in ("rama", "hyprctl"):
        (stubs / name).write_text("#!/bin/sh\nexit 0\n")
        (stubs / name).chmod(0o755)
    bus = tmp_path / "bus.conf"
    bus.write_text(BUS)
    out = tmp_path / "out.json"
    shots = os.environ.get("SH_SHOTS", "")
    env = {k: v for k, v in os.environ.items()
           if k not in ("WAYLAND_DISPLAY", "HYPRLAND_INSTANCE_SIGNATURE")}
    env.update(HOME=str(home), XDG_CONFIG_HOME=str(conf),
               XDG_DATA_HOME=str(home / ".local" / "share"),
               XDG_STATE_HOME=str(home / ".local" / "state"),
               XDG_CACHE_HOME=str(home / ".cache"), DISPLAY=xvfb, GDK_BACKEND="x11",
               GSK_RENDERER="cairo", NO_AT_BRIDGE="1", GTK_A11Y="none",
               PYTHONDONTWRITEBYTECODE="1", PATH=f"{stubs}:{os.environ['PATH']}")
    args = [str(ROOT), str(state), str(out)] + ([shots] if shots else [])
    done = subprocess.run(
        ["dbus-run-session", f"--config-file={bus}", "--", "/usr/bin/python3",
         str(ROOT / "tests" / "gui_rama.py"), *args],
        env=env, capture_output=True, text=True, timeout=120)
    assert done.returncode == 0, done.stderr[-3000:]
    assert "Traceback" not in done.stderr, done.stderr[-3000:]
    r = json.loads(out.read_text())
    assert r["errors"] == []
    assert r["shown"]["flash"] is False and r["shown"]["glow"] is True
    assert r["shown"]["frame"] == 6 and r["shown"]["color.bg"] == ""
    assert r["sensitive"] and not r["banner"]
    assert r["after_off"] == {"flash": False, "keep": "me", "glow": False, "spring": False,
                              "frame": 10, "color.bg": "#203040"}
    assert r["bad_color_kept"] == r["after_off"]  # «red» refused, file untouched
    assert r["shown_bad"] == "#203040"
    assert r["after_undo"] == {"flash": False, "keep": "me", "glow": False, "spring": False,
                               "frame": 10}  # last change back
    assert r["after_reset"] == {"keep": "me"}
    assert r["after_reset_undo"] == r["after_undo"]
    assert ["glow"] in r["history"] and ["frame"] in r["history"]
    assert r["shown"]["toastsSide"] == "right-bottom"
    assert r["choice_labels"] == ["Справа внизу", "Справа вверху", "Сверху по центру"]
    assert r["after_choice"] == dict(r["after_undo"], toastsSide="top")
    assert r["after_choice_undo"] == r["after_undo"]
