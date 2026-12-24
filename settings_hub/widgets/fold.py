"""A row's text with its control on the right, or under the text when both do
not fit side by side (a narrow window, a large text size).

    row.set_child(Fold(texts, control, spacing=12))

Side by side it shares the width as a horizontal GtkBox does. Its minimum is the
wider of the two, not their sum: a row never pushes its control past the edge.
"""

from __future__ import annotations

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gsk", "4.0")
gi.require_version("Graphene", "1.0")
from gi.repository import Graphene, Gsk, Gtk  # noqa: E402

COLUMN = 180  # a text that is longer gets at least this beside its control
UNDER = 6  # between the text and the control under it
H, V = Gtk.Orientation.HORIZONTAL, Gtk.Orientation.VERTICAL


def share(room: int, text: tuple[int, int], control: tuple[int, int],
          stretch: bool = False) -> tuple[int, int] | None:
    """The widths of the two in `room` pixels, each given as (least, natural); None
    when they do not fit, or the text would be a column of single words. What is left
    goes to the text, half of it to a control that stretches."""
    least = max(text[0], min(text[1], COLUMN))
    extra = room - least - control[0]
    if extra < 0:
        return None
    gaps = (max(0, text[1] - least), max(0, control[1] - control[0]))
    if gaps[1] <= gaps[0]:
        more = min(gaps[1], extra // 2)
    else:
        more = min(gaps[1], extra - min(gaps[0], extra // 2))
    if stretch:
        more += max(0, extra - sum(gaps)) // 2
    return room - control[0] - more, control[0] + more


class Fold(Gtk.Widget):
    def __init__(self, text: Gtk.Widget, control: Gtk.Widget, spacing: int = 12) -> None:
        super().__init__(hexpand=True)
        self.text, self.control, self.spacing = text, control, spacing
        text.set_parent(self)
        control.set_parent(self)

    def _widths(self, width: int) -> tuple[int, int] | None:
        return share(width - self.spacing, self.text.measure(H, -1)[:2],
                     self.control.measure(H, -1)[:2], self.control.compute_expand(H))

    def _under(self, width: int) -> int:
        """The control's width when it stands under the text."""
        least, natural = self.control.measure(H, -1)[:2]
        return max(least, width if self.control.compute_expand(H) else min(natural, width))

    def do_get_request_mode(self) -> Gtk.SizeRequestMode:
        return Gtk.SizeRequestMode.HEIGHT_FOR_WIDTH

    def do_measure(self, orientation: Gtk.Orientation, for_size: int):
        if not self.control.get_visible():
            return (*self.text.measure(orientation, for_size)[:2], -1, -1)
        if orientation == H:
            text, control = self.text.measure(H, -1), self.control.measure(H, -1)
            return max(text[0], control[0]), text[1] + self.spacing + control[1], -1, -1
        if for_size < 0:
            for_size = self.do_measure(H, -1)[1]
        widths = self._widths(for_size)
        if widths is not None:
            pair = self.text.measure(V, widths[0]), self.control.measure(V, widths[1])
            return max(p[0] for p in pair), max(p[1] for p in pair), -1, -1
        pair = (self.text.measure(V, for_size), self.control.measure(V, self._under(for_size)))
        return sum(p[0] for p in pair) + UNDER, sum(p[1] for p in pair) + UNDER, -1, -1

    def do_size_allocate(self, width: int, height: int, _baseline: int) -> None:
        if not self.control.get_visible():
            self.text.allocate(width, height, -1, None)
            return
        widths = self._widths(width)
        if widths is not None:
            self.text.allocate(widths[0], height, -1, None)
            self._place(self.control, widths[0] + self.spacing, 0, widths[1], height)
            return
        under = self._under(width)
        tall = self.control.measure(V, under)[0]
        self.text.allocate(width, max(0, height - tall - UNDER), -1, None)
        self._place(self.control, 0, height - tall, under, tall)

    @staticmethod
    def _place(child: Gtk.Widget, x: int, y: int, width: int, height: int) -> None:
        point = Graphene.Point()
        point.x, point.y = x, y
        child.allocate(width, height, -1, Gsk.Transform().translate(point))

    def do_dispose(self) -> None:
        for name in ("text", "control"):
            child = getattr(self, name, None)
            if child is not None:
                child.unparent()
                setattr(self, name, None)
        Gtk.Widget.do_dispose(self)
