"""Icons: the file list's, the shortcut buttons', and the bundled library.

Ported from DAZ Commander's Services/IconCache.cs, BuiltInIcons.cs and
SvgIcon.cs. The shell's icons become the desktop icon theme's, looked up by
content type and cached per extension; a .desktop launcher shows its own
icon, as an .exe did. SVG is drawn by librsvg rather than a hand-written
reader, keeping the three rules the Windows reader had on purpose:

- an icon drawn only in black, or only in white, is a glyph and takes the
  theme's text colour;
- an icon with colours of its own keeps them (except currentColor);
- the drawing itself, not its canvas, is centred in the square, so icon sets
  that leave different margins come out the same size.
"""

from __future__ import annotations

import os
import re
import struct
from dataclasses import dataclass

import gi

gi.require_version("Rsvg", "2.0")
gi.require_version("GdkPixbuf", "2.0")

from gi.repository import Gdk, GdkPixbuf, Gio, GLib, Gtk, Rsvg  # noqa: E402

from ..models.settings import Shortcut, app_directory  # noqa: E402
from . import theme  # noqa: E402

PREFIX = "builtin:"
_MARGIN = 0.04

_type_cache: dict[tuple[str, int], object] = {}
_file_cache: dict[tuple[str, float, int, str], object] = {}


def _icon_theme() -> Gtk.IconTheme | None:
    display = Gdk.Display.get_default()
    return Gtk.IconTheme.get_for_display(display) if display else None


def _lookup_gicon(gicon, size: int):
    icon_theme = _icon_theme()
    if icon_theme is None or gicon is None:
        return None
    try:
        return icon_theme.lookup_by_gicon(gicon, size, 1, Gtk.TextDirection.NONE, 0)
    except (TypeError, GLib.Error):
        return None


def _lookup_name(names: list[str], size: int):
    icon_theme = _icon_theme()
    if icon_theme is None:
        return None
    return icon_theme.lookup_icon(names[0], names[1:], size, 1, Gtk.TextDirection.NONE, 0)


# ================= The file list =================


def folder_icon(size: int = 16):
    key = ("<dir>", size)
    if key not in _type_cache:
        _type_cache[key] = _lookup_name(["folder"], size)
    return _type_cache[key]


def type_icon(name: str, size: int = 16):
    """The icon for a kind of file, going by its name alone and never reading
    the file - for what is inside an archive or on another computer."""
    ext = os.path.splitext(name)[1].lower() or "."
    key = (ext, size)
    if key in _type_cache:
        return _type_cache[key]
    content_type, _uncertain = Gio.content_type_guess(name if ext != "." else "file", None)
    icon = _lookup_gicon(Gio.content_type_get_icon(content_type), size)
    if icon is None:
        icon = _lookup_name(["text-x-generic", "application-x-generic"], size)
    _type_cache[key] = icon
    return icon


def file_icon(path: str, size: int = 16):
    """A file on disk. A launcher carries an icon of its own, so it is read;
    everything else is answered by extension, so a folder of 50,000 files
    still costs one lookup per kind."""
    if path.lower().endswith(".desktop"):
        icon = _desktop_icon(path, size)
        if icon is not None:
            return icon
    return type_icon(os.path.basename(path), size)


def icon_for(path: str, size: int = 16):
    return folder_icon(size) if os.path.isdir(path) else file_icon(path, size)


def _desktop_icon(path: str, size: int):
    try:
        app = Gio.DesktopAppInfo.new_from_filename(path)
    except (TypeError, GLib.Error):
        app = None
    if app is None:
        return None
    gicon = app.get_icon()
    if isinstance(gicon, Gio.FileIcon):
        return load_image_file(gicon.get_file().get_path() or "", size)
    return _lookup_gicon(gicon, size)


# ================= Pictures from files =================


def _texture(pixbuf):
    return Gdk.Texture.new_for_pixbuf(pixbuf) if pixbuf is not None else None


def _scale_factor() -> int:
    return 2


def load_image_file(path: str, size: int):
    """An icon taken from a file chosen explicitly: an .ico, an .svg, a
    picture, or a launcher to borrow one from. Cached until the file changes."""
    if not path or not os.path.isfile(path):
        return None
    try:
        mtime = os.path.getmtime(path)
    except OSError:
        return None
    key = (path, mtime, size, theme.color("text"))
    if key in _file_cache:
        return _file_cache[key]

    lower = path.lower()
    try:
        if lower.endswith(".svg"):
            with open(path, "rb") as handle:
                image = svg_texture(handle.read(), size)
        elif lower.endswith(".ico"):
            with open(path, "rb") as handle:
                image = ico_texture(handle.read(), size)
        elif lower.endswith(".desktop"):
            image = _desktop_icon(path, size)
        else:
            pixels = size * _scale_factor()
            image = _texture(GdkPixbuf.Pixbuf.new_from_file_at_scale(path, pixels, pixels, True))
    except (OSError, GLib.Error, ValueError, struct.error):
        image = None
    _file_cache[key] = image
    return image


def ico_texture(data: bytes, size: int):
    """Picks the frame of an .ico nearest the size it will be drawn at, so
    neither a 16px nor a 256px frame is stretched into place."""
    reserved, kind, count = struct.unpack_from("<HHH", data, 0)
    if reserved != 0 or kind not in (1, 2) or count == 0:
        raise ValueError("not an icon file")
    wanted = size * _scale_factor()
    frames = []
    for index in range(count):
        w, h, colours, _res, planes, bpp, length, offset = struct.unpack_from(
            "<BBBBHHII", data, 6 + index * 16
        )
        frames.append(((w or 256), (h or 256), colours, planes, bpp, length, offset))
    frames.sort(key=lambda f: (abs(f[0] - wanted), -f[0], -f[4]))
    for w, h, colours, planes, bpp, length, offset in frames:
        chunk = data[offset : offset + length]
        try:
            loader = GdkPixbuf.PixbufLoader.new_with_type(
                "png" if chunk[:8] == b"\x89PNG\r\n\x1a\n" else "ico"
            )
            if chunk[:8] != b"\x89PNG\r\n\x1a\n":
                header = struct.pack("<HHH", 0, 1, 1)
                entry = struct.pack(
                    "<BBBBHHII", w if w < 256 else 0, h if h < 256 else 0, colours, 0, planes, bpp, length, 22
                )
                chunk = header + entry + chunk
            loader.write(chunk)
            loader.close()
            pixbuf = loader.get_pixbuf()
            if pixbuf is not None:
                return _texture(pixbuf)
        except GLib.Error:
            continue
    raise ValueError("no readable frame")


# ---- SVG ----

_COLOR = re.compile(
    r"(?P<prop>fill|stroke|stop-color|color|flood-color)\s*(?P<sep>=\s*[\"']|:\s*)(?P<value>#[0-9a-fA-F]{3,8}|rgba?\([^)]*\)|[a-zA-Z]+)"
)


def _parse_color(value: str):
    rgba = Gdk.RGBA()
    if value.lower() in ("none", "transparent", "inherit", "currentcolor") or value.startswith("url"):
        return None
    return rgba if rgba.parse(value) else None


def _black_or_white(rgba: Gdk.RGBA) -> bool:
    r, g, b = (int(round(c * 255)) for c in (rgba.red, rgba.green, rgba.blue))
    most, least = max(r, g, b), min(r, g, b)
    return most - least <= 24 and (most <= 80 or least >= 232)


def ink_svg(text: str, ink: str) -> str:
    """Recolours a one-colour SVG to the text colour, and resolves
    currentColor to it either way."""
    has_gradient = re.search(r"<(linear|radial)Gradient", text) is not None
    colours = []
    for match in _COLOR.finditer(text):
        parsed = _parse_color(match.group("value"))
        if parsed is not None:
            colours.append(parsed)
    glyph = not has_gradient and all(_black_or_white(c) for c in colours)

    if glyph:
        def swap(match):
            parsed = _parse_color(match.group("value"))
            if parsed is None or not _black_or_white(parsed):
                return match.group(0)
            return f"{match.group('prop')}{match.group('sep')}{ink}"

        text = _COLOR.sub(swap, text)
        # Elements that name no fill at all are drawn black by default.
        text = _root_attribute(text, "fill", ink)

    # currentColor always means the text colour.
    return _root_attribute(text, "color", ink, replace=True)


def _root_attribute(text: str, name: str, value: str, replace: bool = False) -> str:
    """Gives the outer <svg> tag an attribute, once: a second copy is invalid XML."""
    match = re.search(r"<svg\b[^>]*>", text, re.IGNORECASE | re.DOTALL)
    if match is None:
        return text
    tag = match.group(0)
    existing = re.search(rf'\s{name}\s*=\s*("[^"]*"|\'[^\']*\')', tag)
    if existing is not None:
        if not replace:
            return text
        tag = tag[: existing.start()] + tag[existing.end():]
    tag = tag[:4] + f' {name}="{value}"' + tag[4:]
    return text[: match.start()] + tag + text[match.end():]


def svg_texture(data: bytes, size: int, ink: str | None = None):
    """Draws an SVG fitted to a square: the artwork, not the canvas, centred
    with a small margin. None when it holds nothing that can be drawn."""
    from .ui import svg_fitted_pixbuf

    ink = ink or theme.color("text")
    text = data.decode("utf-8", errors="replace")
    text = re.sub(r"<!DOCTYPE[^>]*>", "", text, flags=re.IGNORECASE)
    text = ink_svg(text, ink)
    pixbuf = svg_fitted_pixbuf(text, max(1, size * _scale_factor()), _MARGIN)
    return _texture(pixbuf)


# ================= The bundled library =================


@dataclass(frozen=True)
class BuiltInIcon:
    relative: str  # "Alphabet ICO set/A-001.ico"
    display_name: str
    group: str

    @property
    def reference(self) -> str:
        return PREFIX + "buttons/" + self.relative

    @property
    def path(self) -> str:
        return os.path.join(library_folder(), self.relative)


def library_folder() -> str:
    return os.path.join(app_directory(), "buttons")


_catalogue: list[BuiltInIcon] | None = None


def library() -> list[BuiltInIcon]:
    """Every .ico and .svg under buttons/, grouped by subfolder. That folder
    is the place to add more: drop a file in and it appears in the picker."""
    global _catalogue
    if _catalogue is not None:
        return _catalogue
    found = []
    root = library_folder()
    for folder, _dirs, files in os.walk(root):
        for name in files:
            if not name.lower().endswith((".ico", ".svg")):
                continue
            relative = os.path.relpath(os.path.join(folder, name), root)
            group = os.path.dirname(relative)
            found.append(BuiltInIcon(relative, os.path.splitext(name)[0], group))
    found.sort(key=lambda i: (i.group.lower(), i.display_name.lower()))
    _catalogue = found
    return found


def is_built_in(source: str | None) -> bool:
    return bool(source) and source.startswith(PREFIX)


def built_in_path(reference: str) -> str:
    relative = reference[len(PREFIX):]
    if relative.startswith("buttons/"):
        relative = relative[len("buttons/"):]
    return os.path.join(library_folder(), relative)


def shortcut_icon(shortcut: Shortcut, size: int = 48):
    """What a toolbar or strip button shows, honouring a chosen icon and
    falling back to the target's own when the chosen one has gone."""
    source = shortcut.icon_source
    if source:
        path = built_in_path(source) if is_built_in(source) else source
        custom = load_image_file(path, size)
        if custom is not None:
            return custom
    target = shortcut.target
    if not target:
        return None
    if target.lower().endswith(".desktop"):
        icon = _desktop_icon(target, size)
        if icon is not None:
            return icon
    if os.path.isdir(target):
        return folder_icon(size)
    if not os.path.exists(target):
        return None
    return file_icon(target, size)


def image(paintable, size: float) -> Gtk.Image:
    """An Image showing a paintable at a size in layout units."""
    widget = Gtk.Image.new_from_paintable(paintable)
    widget.set_pixel_size(theme.px(size))
    return widget


def clear_caches() -> None:
    """After a theme change: glyph icons have to be drawn again in the new ink."""
    _file_cache.clear()
