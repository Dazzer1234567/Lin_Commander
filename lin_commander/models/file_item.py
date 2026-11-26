"""One row in a file panel. Directories, files and the ".." entry all use this.

Ported from DAZ Commander's Models/FileItem.cs. The Windows attribute bits are
replaced by their nearest Linux meaning: read-only is "this user cannot write
it", hidden is a leading dot, and the executable and symlink bits take the
places Windows gives to archive and system. Entries read out of a zip file keep
the DOS bits the archive stored, which is why ARCHIVE and SYSTEM still exist.
"""

from __future__ import annotations

import time
from enum import IntEnum, IntFlag

from gi.repository import GObject


class Attr(IntFlag):
    NONE = 0
    READONLY = 1
    HIDDEN = 2
    SYSTEM = 4
    DIRECTORY = 16
    ARCHIVE = 32
    EXECUTABLE = 64
    LINK = 128


class SortColumn(IntEnum):
    NAME = 0
    EXTENSION = 1
    SIZE = 2
    DATE = 3
    ATTRIBUTES = 4


def split_name(name: str, is_directory: bool) -> tuple[str, str]:
    """Total Commander splits name and extension into separate columns, but only
    for files, and a leading dot does not start an extension (".bashrc" is all
    name). Returns (display name, extension without the dot).
    """
    if is_directory:
        return name, ""
    dot = name.rfind(".")
    if dot > 0:
        return name[:dot], name[dot + 1 :]
    return name, ""


def format_count(value: int) -> str:
    """C#'s "N0": thousands separated by commas."""
    return f"{value:,}"


class FileItem(GObject.Object):
    __gtype_name__ = "LcFileItem"

    marked = GObject.Property(type=bool, default=False)
    editing = GObject.Property(type=bool, default=False)

    def __init__(
        self,
        full_path: str,
        file_name: str,
        display_name: str | None = None,
        extension: str | None = None,
        is_directory: bool = False,
        is_parent: bool = False,
        size: int = 0,
        modified: float = 0.0,
        attributes: Attr = Attr.NONE,
    ):
        super().__init__()
        self.full_path = full_path
        self.file_name = file_name
        if display_name is None or extension is None:
            display, ext = split_name(file_name, is_directory)
            display_name = display if display_name is None else display_name
            extension = ext if extension is None else extension
        self.display_name = display_name
        self.extension = extension
        self.is_directory = is_directory
        self.is_parent = is_parent
        self.size = size
        # Seconds since the epoch, local time is applied when shown; 0 = unknown.
        self.modified = modified
        self.attributes = Attr(attributes)
        # Set by the view; a Gdk.Paintable or None.
        self.icon = None

    # --- what the columns show -------------------------------------------

    @property
    def size_text(self) -> str:
        if self.is_parent:
            return "<UP>"
        if self.is_directory:
            return "<DIR>"
        return format_count(self.size)

    @property
    def date_text(self) -> str:
        """Blank when there is no date to show: "..", a shared folder, an
        unreadable entry."""
        if self.is_parent or self.modified <= 0:
            return ""
        try:
            return time.strftime("%d.%m.%Y  %H:%M", time.localtime(self.modified))
        except (OverflowError, OSError, ValueError):
            return ""

    @property
    def attr_text(self) -> str:
        if self.is_parent:
            return ""
        a = self.attributes
        first = "r" if a & Attr.READONLY else "-"
        second = "x" if a & Attr.EXECUTABLE else "a" if a & Attr.ARCHIVE else "-"
        third = "h" if a & Attr.HIDDEN else "-"
        fourth = "l" if a & Attr.LINK else "s" if a & Attr.SYSTEM else "-"
        return first + second + third + fourth

    @property
    def is_hidden(self) -> bool:
        return bool(self.attributes & (Attr.HIDDEN | Attr.SYSTEM))

    @staticmethod
    def parent(parent_path: str) -> "FileItem":
        return FileItem(
            full_path=parent_path,
            file_name="..",
            display_name="..",
            extension="",
            is_directory=True,
            is_parent=True,
        )

    def __repr__(self) -> str:  # helps test failures read
        return f"FileItem({self.file_name!r})"
