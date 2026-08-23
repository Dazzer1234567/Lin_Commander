"""Path helpers shared by the models.

The extension and base-name rules deliberately reproduce Foundation's
`URL.pathExtension` / `deletingPathExtension`, because the Name and Ext columns
split on them (FileItem.swift:68-77) and getting `.gitignore` wrong is visible
on every dotfile.
"""

from __future__ import annotations

import os

from gi.repository import GLib


def home() -> str:
    return GLib.get_home_dir()


def downloads() -> str:
    """`~/Downloads` if XDG knows about it, else the literal path."""
    path = GLib.get_user_special_dir(GLib.UserDirectory.DIRECTORY_DOWNLOAD)
    return path or os.path.join(home(), "Downloads")


def config_dir() -> str:
    return os.path.join(GLib.get_user_config_dir(), "lin-commander")


def cache_dir() -> str:
    return os.path.join(GLib.get_user_cache_dir(), "lin-commander")


def extension(name: str) -> str:
    """Foundation's `URL.pathExtension`: a leading dot does not start an
    extension, so ".gitignore" has none while "a.tar.gz" has "gz".
    """
    stem = name.lstrip(".")
    if "." not in stem:
        return ""
    return stem.rsplit(".", 1)[1]


def base_name(name: str) -> str:
    """The name with its extension taken off, so the Name column spends its
    width on the part that distinguishes one file from another.
    """
    ext = extension(name)
    return name if not ext else name[: -(len(ext) + 1)]


def unique_path(path: str) -> str:
    """"report.pdf" -> "report 2.pdf" -> "report 3.pdf" …

    Ported from Transfer.swift:240-254. Used for Keep Both and for extracting
    the same archive twice.
    """
    if not os.path.lexists(path):
        return path

    directory, name = os.path.split(path)
    ext = extension(name)
    stem = base_name(name)
    suffix = f".{ext}" if ext else ""

    counter = 2
    while True:
        candidate = os.path.join(directory, f"{stem} {counter}{suffix}")
        if not os.path.lexists(candidate):
            return candidate
        counter += 1


def is_ancestor(ancestor: str, path: str) -> bool:
    """True when `path` is inside `ancestor`. Guards moving a folder into
    itself, which would otherwise recurse until the disk filled.
    """
    ancestor = os.path.normpath(ancestor)
    path = os.path.normpath(path)
    if ancestor == path:
        return True
    return path.startswith(ancestor.rstrip("/") + "/")


def display_size(size: int, is_directory: bool) -> str:
    """GLib.format_size is decimal SI, the same convention as
    ByteCountFormatter's .file style (FileItem.swift:80).
    """
    return "—" if is_directory else GLib.format_size(max(0, size))
