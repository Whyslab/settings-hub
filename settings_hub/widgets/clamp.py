"""A column of at most MAXIMUM pixels, centred: the pages' rows stay readable
in a maximized window instead of stretching across the screen (GTK 4 has no
clamp of its own without libadwaita, which the window keeps away from).

    scrolled.set_child(Clamp(box))
"""

from __future__ import annotations

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gsk", "4.0")
gi.require_version("Graphene", "1.0")
from gi.repository import Graphene, Gsk, Gtk  # noqa: E402

MAXIMUM = 840  # the page's box, its side padding included


class Clamp(Gtk.Widget):
    def __init__(self, child: Gtk.Widget, maximum: int = MAXIMUM) -> None:
        super().__init__(hexpand=True)
        self.maximum = maximum
        self.child = child
        child.set_parent(self)

    def _width(self, available: int) -> int:
        least = self.child.measure(Gtk.Orientation.HORIZONTAL, -1)[0]
        return max(least, min(available, self.maximum))

    def do_get_request_mode(self) -> Gtk.SizeRequestMode:
        return Gtk.SizeRequestMode.HEIGHT_FOR_WIDTH

    def do_measure(self, orientation: Gtk.Orientation, for_size: int):
        if orientation == Gtk.Orientation.HORIZONTAL:
            least, natural, _, _ = self.child.measure(orientation, -1)
            return least, max(least, min(natural, self.maximum)), -1, -1
        width = self._width(for_size) if for_size >= 0 else -1
        least, natural, _, _ = self.child.measure(orientation, width)
        return least, natural, -1, -1

    def do_size_allocate(self, width: int, height: int, _baseline: int) -> None:
        inner = self._width(width)
        x = max(0, (width - inner) // 2)
        point = Graphene.Point()
        point.x, point.y = x, 0
        self.child.allocate(inner, height, -1, Gsk.Transform().translate(point))

    def do_dispose(self) -> None:
        if self.child is not None:
            self.child.unparent()
            self.child = None
        Gtk.Widget.do_dispose(self)  # GtkWidget's own: controllers, layout, a11y
