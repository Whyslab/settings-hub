"""Registry and strings: every page is complete, exports are well-formed."""

import json
import re
import subprocess
import sys

import pytest
from conftest import ROOT

from settings_hub import registry, strings


def test_ids_unique_and_well_formed():
    ids = [p.id for p in registry.PAGES]
    assert len(ids) == len(set(ids))
    assert all(re.fullmatch(r"[a-z0-9-]+", i) for i in ids)  # settings-open accepts these
    assert ids == ["screen-sleep", "sound", "network", "power", "modes", "themes",
                   "monitor", "wallpaper", "animations", "windows", "appearance", "panel", "rama",
                   "lockscreen",
                   "binds", "game-binds", "input",
                   "notifications", "clipboard", "screenshots", "autostart", "default-apps",
                   "updates", "backups", "security", "datetime", "system",
                   "general", "history"]


def test_groups_are_runs_in_group_order():
    """The sidebar puts a heading where the group changes: one run per group."""
    runs = [p.group for i, p in enumerate(registry.PAGES)
            if i == 0 or registry.PAGES[i - 1].group != p.group]
    assert runs == list(registry.GROUP_ORDER)
    assert all(g in strings.GROUPS for g in registry.GROUP_ORDER)


def test_main_group_is_the_home_tiles_in_their_order():
    pytest.importorskip("gi")  # home.py builds GTK widgets
    from settings_hub.home import TILE_PAGES
    assert tuple(p.id for p in registry.PAGES if p.group == "main") == TILE_PAGES


def test_every_page_has_text_icon_module_and_group():
    for page in registry.PAGES:
        text = strings.PAGES[page.id]
        assert text["title"] and text["keywords"]
        assert page.group in registry.GROUP_ORDER and page.group in strings.GROUPS
        assert page.icon_path.is_file()
        assert (ROOT / "settings_hub" / "pages" / f"{page.module}.py").is_file()
        assert re.fullmatch(r"#[0-9a-f]{6}", page.color)
    assert set(strings.PAGES) == {p.id for p in registry.PAGES}


def test_icon_colour_matches_registry():
    for page in registry.PAGES:
        assert page.color in page.icon_path.read_text()


def test_groups_in_sidebar_order():
    groups = registry.grouped()
    assert [g for g, _ in groups] == list(registry.GROUP_ORDER)
    # The sidebar lists PAGES as they are: a group must not be split or moved.
    assert [p.id for _, ps in groups for p in ps] == [p.id for p in registry.PAGES]


def test_export_pages_json(tmp_path):
    out = tmp_path / "pages.json"
    subprocess.run([sys.executable, "-m", "settings_hub.registry", "pages-json", str(out)],
                   cwd=ROOT, check=True)
    data = json.loads(out.read_text(encoding="utf-8"))
    assert [p["id"] for p in data] == [p.id for p in registry.PAGES]
    for item in data:
        assert set(item) == {"id", "title", "keywords"}
        assert item["title"] == registry.title(item["id"])
        assert isinstance(item["keywords"], list) and item["keywords"]


def test_export_desktop_and_message(tmp_path):
    desk = tmp_path / "s.desktop"
    subprocess.run([sys.executable, "-m", "settings_hub.registry", "desktop", str(desk),
                    "--exec", "/opt/x/settings-open"], cwd=ROOT, check=True)
    text = desk.read_text(encoding="utf-8")
    assert "Exec=/opt/x/settings-open\n" in text
    assert "StartupWMClass=settings-hub" in text
    assert f"Name[ru]={strings.APP_TITLE}" in text
    msg = tmp_path / "m.txt"
    subprocess.run([sys.executable, "-m", "settings_hub.registry", "open-failed", str(msg),
                    "--log", "/var/x/app.log"], cwd=ROOT, check=True)
    assert "/var/x/app.log" in msg.read_text(encoding="utf-8")


def test_bad_registry_command_fails():
    run = subprocess.run([sys.executable, "-m", "settings_hub.registry", "nope", "x"],
                         cwd=ROOT, capture_output=True)
    assert run.returncode == 2


def test_importing_the_core_does_not_import_gtk():
    code = ("import sys; import settings_hub.registry, settings_hub.search, "
            "settings_hub.history, settings_hub.loader, settings_hub.workers; "
            "print('gi' in sys.modules)")
    out = subprocess.run([sys.executable, "-c", code], cwd=ROOT, check=True,
                         capture_output=True, text=True).stdout
    assert out.strip() == "False"


def test_every_history_backend_has_a_name_for_people():
    """The History page shows strings.BACKENDS[name]; a missing one shows the raw id."""
    import importlib
    import pkgutil

    import settings_hub.backends as pkg
    from settings_hub.variables import backend as hypr_vars

    names = {hypr_vars.BACKEND, "settings"}
    for info in pkgutil.iter_modules(pkg.__path__):
        module = importlib.import_module(f"settings_hub.backends.{info.name}")
        for attr in ("BACKEND", "THEME"):
            value = getattr(module, attr, None)
            if isinstance(value, str):
                names.add(value)
    assert names - set(strings.BACKENDS) == set()


def test_every_page_says_what_it_is_for():
    """The line under each page's title: one per page, short enough for one line."""
    assert set(strings.PAGE_ABOUT) == {p.id for p in registry.PAGES}
    for page_id, text in strings.PAGE_ABOUT.items():
        assert text and len(text) <= 80, page_id
        assert not text.endswith("."), page_id
