"""The window's own look, independent of the system GTK theme.

1. The process uses GTK's built-in theme ("Default"), whatever gtk-theme-name
   the desktop sets; if something sets it back, notify::gtk-theme-name sets it
   again -- only when the value differs, or the handler would call itself.
2. style/base.css is loaded at priority USER + 100, above ~/.config/gtk-4.0/gtk.css.
3. base.css uses only literal colours and its own --sh-* variables, never named
   @colors: a gtk.css full of @define-color would otherwise leak in through the
   built-in theme.
4. The colour theme chosen on the Themes page (wallpaper-theme) writes
   ~/.local/state/wallpaper-theme/settings-hub.css: --sh-* values for the dark
   look only. It is loaded above base.css and re-read whenever it changes, so
   the window recolours itself while open. An empty file changes nothing.
5. The font (Onest, style/fonts, SIL OFL) is added to fontconfig for this
   process only, nothing is installed. It is a provider of its own
   (set_own_font), so the window can follow the desktop's interface font
   instead; text sizes in base.css are rem, which follow that font's size and
   the text scale either way.
6. Light/dark follows Gtk.Settings:gtk-interface-color-scheme (base.css has
   @media (prefers-color-scheme: dark)). If the platform does not say, the
   GNOME color-scheme setting is used. A forced scheme (for screenshots) wins.
"""

from __future__ import annotations

import ctypes
import ctypes.util
import logging
import os
from pathlib import Path

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
from gi.repository import Gdk, Gio, GObject, Gtk  # noqa: E402

from . import registry  # noqa: E402

log = logging.getLogger(__name__)

THEME = "Default"
# The desktop's icon theme too: zafiro-dark draws a folder for the search field's
# icon on a scaled screen and has no "folder-open-symbolic" at all (24.12.2026).
# GTK depends on this one; without it GTK's built-in icons are used.
ICON_THEME = "Adwaita"
CSS_PATH = registry.ROOT / "style" / "base.css"
FONT_DIR = registry.ROOT / "style" / "fonts"
PRIORITY = Gtk.STYLE_PROVIDER_PRIORITY_USER + 100
OWN_FONT_CSS = ('window { font-family: "Onest", "Adwaita Sans", "Inter", "Noto Sans", '
                'sans-serif; }\n')


def palette_css_path() -> Path:
    env = os.environ.get("SETTINGS_HUB_THEME_CSS")
    return Path(env) if env else (
        Path.home() / ".local" / "state" / "wallpaper-theme" / "settings-hub.css")

SCHEMES = {
    "light": Gtk.InterfaceColorScheme.LIGHT,
    "dark": Gtk.InterfaceColorScheme.DARK,
}
_GNOME = {"prefer-dark": Gtk.InterfaceColorScheme.DARK,
          "prefer-light": Gtk.InterfaceColorScheme.LIGHT}


def load_fonts(directory: Path = FONT_DIR) -> int:
    """Make the bundled fonts usable by this process; returns how many were added.

    Before the first text is laid out: Pango reads the font list once.
    """
    try:
        fc = ctypes.CDLL("libfontconfig.so.1")
    except OSError:
        name = ctypes.util.find_library("fontconfig")  # runs ldconfig: only as a fallback
        try:
            fc = ctypes.CDLL(name) if name else None
        except OSError as exc:
            log.warning("fontconfig: %s", exc)
            fc = None
    if fc is None or not hasattr(fc, "FcConfigAppFontAddFile"):
        return 0
    fc.FcConfigAppFontAddFile.argtypes = [ctypes.c_void_p, ctypes.c_char_p]
    fc.FcConfigAppFontAddFile.restype = ctypes.c_int
    added = 0
    for path in sorted(directory.glob("*.ttf")):
        if fc.FcConfigAppFontAddFile(None, os.fsencode(path)):
            added += 1
        else:
            log.warning("font not added: %s", path)
    return added


class Theme:
    def __init__(self, display: Gdk.Display, forced_scheme: str | None = None) -> None:
        load_fonts()
        self.settings = Gtk.Settings.get_for_display(display)
        self._forced = SCHEMES.get(forced_scheme or "")
        self._gnome: Gio.Settings | None = None

        self._keep_theme()
        for name in ("notify::gtk-theme-name", "notify::gtk-icon-theme-name"):
            self.settings.connect(name, lambda *_: self._keep_theme())

        self.provider = Gtk.CssProvider()
        self.provider.connect("parsing-error", self._on_css_error)
        self.provider.load_from_path(str(CSS_PATH))
        # Since GTK 4.20 each provider answers @media (prefers-color-scheme)
        # from its own property; GTK binds it only for the providers it
        # creates itself, so ours follows the settings value explicitly.
        self.settings.bind_property("gtk-interface-color-scheme", self.provider,
                                    "prefers-color-scheme",
                                    GObject.BindingFlags.SYNC_CREATE)
        Gtk.StyleContext.add_provider_for_display(display, self.provider, PRIORITY)

        self.own_font = Gtk.CssProvider()
        self.own_font.connect("parsing-error", self._on_css_error)
        Gtk.StyleContext.add_provider_for_display(display, self.own_font, PRIORITY)
        self.set_own_font(True)

        self.palette_path = palette_css_path()
        self.palette = Gtk.CssProvider()
        self.palette.connect("parsing-error", self._on_css_error)
        self.settings.bind_property("gtk-interface-color-scheme", self.palette,
                                    "prefers-color-scheme",
                                    GObject.BindingFlags.SYNC_CREATE)
        self._load_palette()
        Gtk.StyleContext.add_provider_for_display(display, self.palette, PRIORITY + 1)
        # The theme command replaces the file (rename): watch the folder's entry.
        self._monitor = Gio.File.new_for_path(str(self.palette_path)).monitor_file(
            Gio.FileMonitorFlags.WATCH_MOVES, None)
        self._monitor.connect("changed", lambda *_: self._load_palette())

        if self._forced is not None:
            self._set_scheme(self._forced)
            self.settings.connect("notify::gtk-interface-color-scheme",
                                  lambda *_: self._set_scheme(self._forced))
        elif self.settings.get_property("gtk-interface-color-scheme") in (
                Gtk.InterfaceColorScheme.DEFAULT, Gtk.InterfaceColorScheme.UNSUPPORTED):
            self._follow_gnome()

    def set_own_font(self, own: bool) -> None:
        """The bundled font, or (False) whatever the desktop's interface font is."""
        self.own_font.load_from_string(OWN_FONT_CSS if own else "")

    def _load_palette(self) -> None:
        try:
            text = self.palette_path.read_text(encoding="utf-8")
        except OSError:
            text = ""
        self.palette.load_from_string(text)

    def _keep_theme(self) -> None:
        if self.settings.get_property("gtk-theme-name") != THEME:
            self.settings.set_property("gtk-theme-name", THEME)
        if self.settings.get_property("gtk-icon-theme-name") != ICON_THEME:
            self.settings.set_property("gtk-icon-theme-name", ICON_THEME)

    def _set_scheme(self, scheme: Gtk.InterfaceColorScheme) -> None:
        if self.settings.get_property("gtk-interface-color-scheme") != scheme:
            self.settings.set_property("gtk-interface-color-scheme", scheme)

    def set_scheme(self, name: str) -> None:
        """The General page's theme: "system" follows the desktop again.

        A forced scheme (screenshots) wins over the setting.
        """
        if self._forced is not None:
            return
        if name in SCHEMES:
            self._set_scheme(SCHEMES[name])
            return
        self._set_scheme(Gtk.InterfaceColorScheme.DEFAULT)
        self._follow_gnome()

    def _follow_gnome(self) -> None:
        if self._gnome is not None:  # already following; just re-read
            self._apply_gnome()
            return
        source = Gio.SettingsSchemaSource.get_default()
        schema = source.lookup("org.gnome.desktop.interface", True) if source else None
        if schema is None or not schema.has_key("color-scheme"):
            return
        self._gnome = Gio.Settings.new("org.gnome.desktop.interface")
        self._gnome.connect("changed::color-scheme", lambda *_: self._apply_gnome())
        self._apply_gnome()

    def _apply_gnome(self) -> None:
        value = self._gnome.get_string("color-scheme") if self._gnome else ""
        self._set_scheme(_GNOME.get(value, Gtk.InterfaceColorScheme.DEFAULT))

    @staticmethod
    def _on_css_error(_provider, section, error) -> None:
        log.warning("base.css: %s at %s", error.message, section.to_string())
