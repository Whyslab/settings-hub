"""Page icons: the page colour, made readable on the light and the dark look."""

import pytest

from settings_hub import registry

pytest.importorskip("gi")  # CI's plain Python has no GTK; the window job has
from settings_hub.widgets import icons  # noqa: E402


@pytest.mark.parametrize("dark", [False, True])
def test_every_page_icon_stands_out_on_every_background(dark):
    backs = icons.DARK_BACKGROUNDS if dark else icons.LIGHT_BACKGROUNDS
    for page in registry.PAGES:
        shown = icons._rgb(icons.readable(page.color, dark))
        for back in backs:
            assert icons.contrast(shown, icons._rgb(back)) >= icons.MIN_CONTRAST, (page.id, back)


def test_a_colour_that_already_stands_out_is_kept():
    assert icons.readable("#007aff", False) == "#007aff"
    assert icons.readable("#34c759", True) == "#34c759"


def test_pale_goes_darker_on_light_and_dim_goes_lighter_on_dark():
    pale, dim = "#64d2ff", "#5856d6"
    assert icons._luminance(icons._rgb(icons.readable(pale, False))) < \
        icons._luminance(icons._rgb(pale))
    assert icons._luminance(icons._rgb(icons.readable(dim, True))) > \
        icons._luminance(icons._rgb(dim))
