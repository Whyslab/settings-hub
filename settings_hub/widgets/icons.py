"""Line icons in the text colour of the widget they sit in.

    icon = Icon("sound", size=18)

An icon is drawn from a small SVG with its stroke set to the widget's CSS
colour at draw time, so it follows the theme, a selected row, a hover; no icon
theme is involved (the window keeps away from the desktop's GTK theme). Without
librsvg it falls back to the page's coloured square from style/icons.
"""

from __future__ import annotations

import logging
from functools import lru_cache

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import Gtk  # noqa: E402

from .. import registry  # noqa: E402

try:
    gi.require_version("Rsvg", "2.0")
    from gi.repository import Rsvg  # noqa: E402
except (ImportError, ValueError):  # librsvg's typelib is not installed
    Rsvg = None

log = logging.getLogger(__name__)

# 24x24, stroke only. One per page id, plus the ones the window itself uses.
SHAPES = {
    "screen-sleep": '<path d="M20 14.5A8 8 0 0 1 9.5 4a8 8 0 1 0 10.5 10.5z"/>',
    "wallpaper": ('<rect x="3" y="5" width="18" height="14" rx="2"/>'
                  '<circle cx="9" cy="10" r="1.6"/><path d="M4 17l5-4.5 3.5 3 3-2.5L20 17"/>'),
    "themes": ('<circle cx="12" cy="12" r="9"/><path d="M12 3v18"/>'
               '<path d="M12 8h7.5M12 12h9M12 16h7.5"/>'),
    "animations": '<path d="M12 4l1.8 5.2L19 11l-5.2 1.8L12 18l-1.8-5.2L5 11l5.2-1.8z"/>',
    "binds": ('<rect x="3" y="6" width="18" height="12" rx="2"/>'
              '<path d="M7 10h.01M11 10h.01M15 10h.01M8 14h8"/>'),
    "game-binds": ('<rect x="3" y="8" width="18" height="9" rx="4.5"/>'
                   '<path d="M8 11v3M6.5 12.5h3M16 12.5h.01"/>'),
    "windows": '<rect x="3" y="5" width="18" height="14" rx="2"/><path d="M3 9h18"/>',
    "input": '<rect x="7" y="3" width="10" height="18" rx="5"/><path d="M12 7v3"/>',
    "general": ('<path d="M4 7h10M18 7h2M4 17h2M10 17h10"/>'
                '<circle cx="16" cy="7" r="2"/><circle cx="8" cy="17" r="2"/>'),
    "system": ('<rect x="6" y="6" width="12" height="12" rx="2"/>'
               '<path d="M9 3v3M15 3v3M9 18v3M15 18v3M3 9h3M3 15h3M18 9h3M18 15h3"/>'),
    "sound": '<path d="M5 10v4h3l4 3V7l-4 3z"/><path d="M16 9a4 4 0 0 1 0 6"/>',
    "network": ('<path d="M4 10a12 12 0 0 1 16 0"/><path d="M7 13.5a7.5 7.5 0 0 1 10 0"/>'
                '<path d="M12 17h.01"/>'),
    "power": '<rect x="3" y="8" width="16" height="8" rx="2"/><path d="M22 11v2"/>',
    "modes": '<path d="M5 17a8 8 0 1 1 14 0"/><path d="M12 13l3-4"/>',
    "history": '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
    "monitor": '<rect x="3" y="4" width="18" height="12" rx="2"/><path d="M8 20h8M12 16v4"/>',
    "notifications": ('<path d="M6 16V11a6 6 0 0 1 12 0v5l1.5 2h-15z"/>'
                      '<path d="M10 20.5a2 2 0 0 0 4 0"/>'),
    "autostart": '<circle cx="12" cy="12" r="9"/><path d="M10 8.5v7l5.5-3.5z"/>',
    "updates": '<path d="M12 4v11M7.5 10.5L12 15l4.5-4.5"/><path d="M5 19h14"/>',
    "home": '<path d="M4 11l8-6 8 6v8a1 1 0 0 1-1 1h-4v-6h-6v6H5a1 1 0 0 1-1-1z"/>',
    "chevron": '<path d="M9 6l6 6-6 6"/>',
    "appearance": '<path d="M4 19l5-14h1l5 14M6.2 13.5h7.6"/><path d="M17 11v8M15 14.5h4"/>',
    "panel": ('<rect x="3" y="4" width="18" height="16" rx="2"/>'
              '<path d="M3 9h18M6.5 6.5h.01M10 6.5h4"/>'),
    "rama": ('<rect x="3" y="4" width="18" height="16" rx="2"/>'
             '<rect x="6.5" y="7.5" width="11" height="9" rx="3"/>'),
    "lockscreen": ('<rect x="5" y="11" width="14" height="9" rx="2"/>'
                   '<path d="M8 11V8a4 4 0 0 1 8 0v3M12 15v2"/>'),
    "default-apps": ('<rect x="4" y="4" width="7" height="7" rx="1.5"/>'
                     '<rect x="13" y="4" width="7" height="7" rx="1.5"/>'
                     '<rect x="4" y="13" width="7" height="7" rx="1.5"/>'
                     '<rect x="13" y="13" width="7" height="7" rx="1.5"/>'),
    "backups": ('<path d="M4.5 12a7.5 7.5 0 1 0 2.3-5.4"/><path d="M4.5 3.5v4h4"/>'
                '<path d="M12 8v4l2.8 2"/>'),
    "datetime": ('<circle cx="12" cy="12" r="8.5"/><path d="M12 7v5l3.2 2"/>'
                 '<path d="M3.5 12h2M18.5 12h2"/>'),
    "clipboard": ('<rect x="6" y="5" width="12" height="16" rx="2"/>'
                  '<rect x="9" y="3" width="6" height="3.5" rx="1"/><path d="M9 12h6M9 16h4"/>'),
    "screenshots": ('<path d="M4 8V6a2 2 0 0 1 2-2h2M16 4h2a2 2 0 0 1 2 2v2'
                    'M20 16v2a2 2 0 0 1-2 2h-2M8 20H6a2 2 0 0 1-2-2v-2"/>'
                    '<circle cx="12" cy="12" r="3"/>'),
    "security": ('<path d="M12 3l7 2.7v5.6c0 4.4-3 7.6-7 8.7-4-1.1-7-4.3-7-8.7V5.7z"/>'
                 '<path d="M9 12l2.2 2.2L15.5 10"/>'),
    "command": ('<rect x="3" y="5" width="18" height="14" rx="2"/>'
                '<path d="M7 10l3 2-3 2M12 15h5"/>'),
    "edit": '<path d="M4 20h4L19 9l-4-4L4 16z"/><path d="M13.5 6.5l4 4"/>',
    "work": ('<rect x="3" y="8" width="18" height="11" rx="2"/>'
             '<path d="M9 8V6a1.5 1.5 0 0 1 1.5-1.5h3A1.5 1.5 0 0 1 15 6v2M3 13h18"/>'),
    "travel": '<path d="M12 21s6.5-5.8 6.5-11a6.5 6.5 0 0 0-13 0c0 5.2 6.5 11 6.5 11z"/>'
              '<circle cx="12" cy="10" r="2.3"/>',
    "search": '<circle cx="11" cy="11" r="6"/><path d="M15.5 15.5L20 20"/>',
}

SVG = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" '
       'stroke="{color}" stroke-opacity="{alpha}" stroke-width="1.8" '
       'stroke-linecap="round" stroke-linejoin="round">{body}</svg>')


@lru_cache(maxsize=256)
def _handle(name: str, color: str, alpha: str):
    try:
        return Rsvg.Handle.new_from_data(
            SVG.format(color=color, alpha=alpha, body=SHAPES[name]).encode())
    except Exception as exc:  # a broken shape must not take the window down
        log.warning("icon %s: %s", name, exc)
        return None


class Icon(Gtk.DrawingArea):
    def __init__(self, name: str, size: int = 18) -> None:
        super().__init__(content_width=size, content_height=size)
        self.name = name
        self.add_css_class("sh-glyph")
        self.set_valign(Gtk.Align.CENTER)
        self.set_halign(Gtk.Align.CENTER)
        self.set_can_target(False)  # clicks go to the button around it
        self.set_draw_func(self._draw)
        # A selected or hovered row changes the colour; draw again with it.
        self.connect("state-flags-changed", lambda *_: self.queue_draw())

    def _draw(self, _area, cr, width: int, height: int) -> None:
        rgba = self.get_color()
        color = "#{:02x}{:02x}{:02x}".format(*(round(c * 255) for c in
                                               (rgba.red, rgba.green, rgba.blue)))
        handle = _handle(self.name, color, f"{rgba.alpha:.3f}")
        if handle is None:
            return
        rect = Rsvg.Rectangle()
        rect.x, rect.y, rect.width, rect.height = 0, 0, width, height
        handle.render_document(cr, rect)


# The backgrounds a page icon sits on (base.css: --sh-sidebar, --sh-card), light and dark.
LIGHT_BACKGROUNDS = ("#e7e7ea", "#ffffff")
DARK_BACKGROUNDS = ("#1b1c21", "#212329")
MIN_CONTRAST = 3.0  # WCAG for graphics


def _luminance(rgb: tuple[float, float, float]) -> float:
    def channel(c: float) -> float:
        return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4
    r, g, b = (channel(c) for c in rgb)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast(a: tuple[float, float, float], b: tuple[float, float, float]) -> float:
    la, lb = sorted((_luminance(a), _luminance(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


def _rgb(color: str) -> tuple[float, float, float]:
    return tuple(int(color[i:i + 2], 16) / 255 for i in (1, 3, 5))


@lru_cache(maxsize=128)
def readable(color: str, dark: bool) -> str:
    """The page colour, darkened (light look) or lightened (dark look) just
    enough to stand out at 3:1 on every background it is drawn on: a pale
    yellow on the light sidebar, a graphite on the dark one."""
    base = _rgb(color)
    backs = [_rgb(c) for c in (DARK_BACKGROUNDS if dark else LIGHT_BACKGROUNDS)]
    target = 1.0 if dark else 0.0
    rgb = base
    for step in range(21):
        t = step / 20
        rgb = tuple(c + (target - c) * t for c in base)
        if all(contrast(rgb, back) >= MIN_CONTRAST for back in backs):
            break
    return "#{:02x}{:02x}{:02x}".format(*(round(c * 255) for c in rgb))


class PageIcon(Icon):
    """A page's line icon in the page's own colour: its identity in the
    sidebar, the page heading and the home tiles. The colour is made readable
    for the light or the dark look, told by the widget's text colour."""

    def __init__(self, name: str, color: str, size: int = 22) -> None:
        super().__init__(name, size)
        self.color = color
        self.remove_css_class("sh-glyph")
        self.add_css_class("sh-page-icon")

    def _draw(self, _area, cr, width: int, height: int) -> None:
        fg = self.get_color()
        dark = _luminance((fg.red, fg.green, fg.blue)) > 0.5  # light text: the dark look
        handle = _handle(self.name, readable(self.color, dark), "1.000")
        if handle is None:
            return
        rect = Rsvg.Rectangle()
        rect.x, rect.y, rect.width, rect.height = 0, 0, width, height
        handle.render_document(cr, rect)


def page_icon(name: str, size: int = 22) -> Gtk.Widget:
    """A page's coloured icon; without librsvg its coloured square from style/icons."""
    page = registry.get(name)
    if page is None:
        return icon(name, size)
    if Rsvg is not None and name in SHAPES:
        return PageIcon(name, page.color, size)
    image = Gtk.Image.new_from_file(str(page.icon_path))
    image.set_pixel_size(size)
    image.add_css_class("sh-icon")
    return image


def icon(name: str, size: int = 18) -> Gtk.Widget:
    """A line icon; without librsvg the page's coloured square (or nothing)."""
    if Rsvg is not None and name in SHAPES:
        return Icon(name, size)
    page = registry.get(name)
    if page is not None:
        image = Gtk.Image.new_from_file(str(page.icon_path))
        image.set_pixel_size(size)
        image.add_css_class("sh-icon")
        return image
    return Gtk.Box(width_request=size, height_request=size)
