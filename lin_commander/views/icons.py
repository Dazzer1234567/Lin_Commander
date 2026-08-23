"""SF Symbol -> Adwaita icon names.

Every name here was checked against the installed theme, but themes vary, so
`name()` falls back down a chain and finally to a glyph that always exists —
a missing icon shows as something sensible rather than an empty button.
"""

from __future__ import annotations

from gi.repository import Gdk, Gtk

# SF Symbol used by the Mac version -> ordered Linux candidates.
_MAP: dict[str, tuple[str, ...]] = {
    # Pane header
    "chevron.right": ("go-next-symbolic",),
    "chevron.left": ("go-previous-symbolic",),
    "bookmark": ("user-bookmarks-symbolic",),
    "arrowshape.left.fill": ("go-up-symbolic",),
    "line.3.horizontal.decrease.circle": (
        "funnel-symbolic", "view-filter-symbolic", "edit-find-symbolic",
        "system-search-symbolic",
    ),
    "magnifyingglass": ("system-search-symbolic", "edit-find-symbolic"),
    "xmark.circle.fill": ("edit-clear-symbolic", "window-close-symbolic"),
    "chevron.compact.right": ("pan-end-symbolic", "go-next-symbolic"),
    # Top bar
    "arrow.down.circle": ("folder-download-symbolic", "go-down-symbolic"),
    "folder.fill": ("folder-symbolic",),
    # Centre strip
    "arrow.right.doc.on.clipboard": ("edit-copy-symbolic",),
    "arrow.right.square": ("go-next-symbolic",),
    "arrow.up.bin": (
        "archive-extract-symbolic", "package-x-generic-symbolic",
        "application-x-addon-symbolic", "folder-download-symbolic",
    ),
    "arrow.left.arrow.right": (
        "object-flip-horizontal-symbolic", "media-playlist-shuffle-symbolic",
        "go-next-symbolic",
    ),
    "equal.square": ("go-jump-symbolic", "object-select-symbolic"),
    "rectangle.split.2x1": ("view-dual-symbolic", "view-grid-symbolic"),
    # Footer / dialogs
    "archivebox": (
        "package-x-generic-symbolic", "application-x-addon-symbolic",
        "folder-symbolic",
    ),
    "archivebox.fill": (
        "package-x-generic-symbolic", "application-x-addon-symbolic",
        "folder-symbolic",
    ),
    "eye": ("view-reveal-symbolic",),
    "lock": ("changes-prevent-symbolic", "dialog-error-symbolic"),
    "trash": ("user-trash-symbolic",),
    "folder": ("folder-symbolic",),
    "doc": ("text-x-generic-symbolic",),
    "exclamationmark.triangle": ("dialog-warning-symbolic",),
}

_FALLBACK = "image-missing-symbolic"
_resolved: dict[str, str] = {}


def name(symbol: str) -> str:
    """The best available icon name for one SF Symbol."""
    cached = _resolved.get(symbol)
    if cached is not None:
        return cached

    candidates = _MAP.get(symbol, (symbol,))
    chosen = candidates[0]

    display = Gdk.Display.get_default()
    if display is not None:
        theme = Gtk.IconTheme.get_for_display(display)
        for candidate in candidates:
            if theme.has_icon(candidate):
                chosen = candidate
                break
        else:
            chosen = _FALLBACK

    _resolved[symbol] = chosen
    return chosen


def image(symbol: str, pixel_size: int | None = None) -> Gtk.Image:
    widget = Gtk.Image.new_from_icon_name(name(symbol))
    if pixel_size is not None:
        widget.set_pixel_size(pixel_size)
    return widget
