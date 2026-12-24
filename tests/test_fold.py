"""How a row shares its width between the text and the control (widgets/fold.py)."""

import pytest

pytest.importorskip("gi")
try:
    from settings_hub.widgets.fold import COLUMN, share
except (ImportError, ValueError):  # no GTK 4 here
    pytest.skip("needs GTK 4", allow_module_level=True)

SIZES = [(0, 0), (30, 30), (60, 400), (120, 180), (200, 200)]


@pytest.mark.parametrize("stretch", [False, True])
@pytest.mark.parametrize("text", SIZES)
@pytest.mark.parametrize("control", SIZES)
def test_the_two_fill_the_room_and_neither_gets_less_than_it_needs(text, control, stretch):
    needs = max(text[0], min(text[1], COLUMN))
    for room in range(0, 900, 7):
        got = share(room, text, control, stretch)
        assert (got is None) == (room < needs + control[0])
        if got is None:
            continue
        assert sum(got) == room
        assert got[0] >= needs and got[1] >= control[0]
        assert stretch or got[1] <= control[1]


def test_with_room_enough_the_control_has_its_natural_width():
    assert share(700, (60, 400), (120, 180)) == (520, 180)


def test_a_control_that_stretches_gets_half_of_what_is_left():
    assert share(800, (60, 100), (80, 100), stretch=True) == (400, 400)


def test_a_long_text_does_not_squeeze_a_control_that_needs_little():
    assert share(330, (60, 400), (120, 130)) == (200, 130)


def test_a_long_text_is_never_a_column_of_single_words():
    assert share(COLUMN + 119, (60, 400), (120, 120)) is None
    assert share(COLUMN + 120, (60, 400), (120, 120)) == (COLUMN, 120)


def test_when_both_are_squeezed_they_share_what_there_is():
    assert share(500, (60, 400), (120, 380)) == (280, 220)  # the surplus in halves
    assert share(400, (60, 100), (120, 600)) == (100, 300)  # a short text takes its own only
