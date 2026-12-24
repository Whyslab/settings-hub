"""The window keeps its own GTK and icon theme, whatever the desktop's are."""

import pytest


class Look(dict):
    def get_property(self, name):
        return self[name]

    def set_property(self, name, value):
        self[name] = value


def test_the_desktop_themes_do_not_reach_the_window():
    """zafiro-dark drew a folder in the search field on a scaled screen and "no
    picture" on the System page's folder buttons (24.12.2026)."""
    pytest.importorskip("gi")
    from types import SimpleNamespace

    from settings_hub.theme import Theme

    look = Look({"gtk-theme-name": "Monochrome-Vivid", "gtk-icon-theme-name": "zafiro-dark"})
    Theme._keep_theme(SimpleNamespace(settings=look))
    assert look == {"gtk-theme-name": "Default", "gtk-icon-theme-name": "Adwaita"}
