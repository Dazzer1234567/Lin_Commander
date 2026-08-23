"""One row in a pane, ported from FileItem.swift.

A GObject rather than a plain dataclass for two reasons: Gio.ListStore needs a
GType, and the `marked` flag must be notifiable so a cell can repaint itself
without the whole list being rebuilt.
"""

from __future__ import annotations

import os

from gi.repository import Gio, GLib, GObject

from . import paths
from .archive_index import DISTANT_PAST, ArchiveNode

# One enumerate_children pass supplies everything FileItem.resourceKeys asked
# for (FileItem.swift:29-32).
QUERY_ATTRIBUTES = ",".join((
    "standard::name",
    "standard::type",
    "standard::size",
    "standard::is-hidden",
    "standard::is-backup",
    "standard::is-symlink",
    "standard::icon",
    "standard::content-type",
    "time::modified",
))

# Themed icons are looked up per content type, not per file, so a directory of
# 5,000 photos costs one lookup rather than 5,000.
_icon_cache: dict[str, Gio.Icon] = {}


class FileItem(GObject.Object):
    __gtype_name__ = "LcFileItem"

    # The only GObject property: cells bind to it to paint marks red.
    #
    # Always write it through `set_marked`. PyGObject emits notify:: on every
    # assignment, changed or not, and marks are re-applied across the whole
    # store after each reload — assigning directly would repaint every visible
    # cell each time.
    marked = GObject.Property(type=bool, default=False)

    def __init__(
        self,
        path: str,
        name: str,
        is_directory: bool,
        is_symlink: bool,
        is_hidden: bool,
        size: int,
        modified: float,
        icon: Gio.Icon | None,
        is_virtual: bool = False,
        archive_path: str | None = None,
    ):
        super().__init__()
        self.path = path
        self.name = name
        self.is_directory = is_directory
        self.is_symlink = is_symlink
        self.is_hidden = is_hidden
        self.size = size
        self.modified = modified
        self.icon = icon
        # True for rows describing an entry inside an archive rather than a file
        # on disk. Their `path` is an identifier, not something that can be
        # opened, so anything touching the filesystem must check this first.
        self.is_virtual = is_virtual
        # Path within the archive, for virtual rows only.
        self.archive_path = archive_path
        self._collation_key: bytes | None = None

    def set_marked(self, value: bool) -> None:
        """Assigns `marked` only when it actually changes, so notify:: fires
        once per real transition rather than once per store sweep.
        """
        value = bool(value)
        if value != self.marked:
            self.marked = value

    # --- derived display values (FileItem.swift:65-108) --------------------

    @property
    def navigable(self) -> bool:
        """macOS also excluded packages (.app, .rtfd) here; Linux has no
        equivalent concept, so a directory is simply navigable.
        """
        return self.is_directory

    @property
    def ext(self) -> str:
        """Extension shown in its own column. Folders have none."""
        return "" if self.navigable else paths.extension(self.name)

    @property
    def base_name(self) -> str:
        return self.name if self.navigable else paths.base_name(self.name)

    @property
    def collation_key(self) -> bytes:
        """Key for the Name column's sort.

        `utf8_collate_key_for_filename` orders digit runs numerically, so
        "file2" comes before "file10" — the same natural ordering
        localizedStandardCompare gave the Mac version (PaneView.swift:209).
        Computed once per row: the sorter asks for it O(n log n) times.
        """
        if self._collation_key is None:
            self._collation_key = GLib.utf8_collate_key_for_filename(self.base_name, -1)
        return self._collation_key

    @property
    def display_size(self) -> str:
        return paths.display_size(self.size, self.navigable)

    @property
    def display_date(self) -> str:
        if self.modified == DISTANT_PAST:
            return "—"
        return GLib.DateTime.new_from_unix_local(int(self.modified)).format("%x %H:%M")

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return f"<FileItem {self.path!r}>"


def from_file_info(info: Gio.FileInfo, directory: str) -> FileItem:
    """Builds a row from one enumerate_children result."""
    name = info.get_name()
    file_type = info.get_file_type()
    is_symlink = info.get_is_symlink()

    is_directory = file_type == Gio.FileType.DIRECTORY
    if is_symlink and not is_directory:
        # NOFOLLOW_SYMLINKS reports the link itself, but a symlink pointing at a
        # folder must still be enterable — the Mac version followed links here.
        is_directory = os.path.isdir(os.path.join(directory, name))

    modified = info.get_modification_date_time()
    return FileItem(
        path=os.path.join(directory, name),
        name=name,
        is_directory=is_directory,
        is_symlink=is_symlink,
        # Gio's notion covers dotfiles *and* a directory's .hidden file, which
        # is the closest thing to the Mac's isHiddenKey.
        is_hidden=info.get_is_hidden() or info.get_is_backup(),
        size=info.get_size(),
        modified=modified.to_unix() if modified else DISTANT_PAST,
        icon=info.get_icon(),
    )


def from_archive_node(node: ArchiveNode, archive: str) -> FileItem:
    """A row standing for an entry inside an archive. The path is synthesised as
    archive-path + inner-path: it never exists on disk, but it is stable and
    unique, which is all the list needs for identity and selection
    (FileItem.swift:37-48).
    """
    return FileItem(
        path=archive + "/" + node.path,
        name=node.name,
        is_directory=node.is_directory,
        is_symlink=False,
        is_hidden=node.name.startswith("."),
        size=node.size,
        modified=node.modified,
        icon=icon_for_name(node.name, node.is_directory),
        is_virtual=True,
        archive_path=node.path,
    )


def icon_for_name(name: str, is_directory: bool) -> Gio.Icon:
    """Virtual rows have no file to ask about, so the icon comes from the name's
    guessed content type instead of the path (FileItem.swift:90-95).
    """
    if is_directory:
        key = "inode/directory"
    else:
        guessed, _ = Gio.content_type_guess(name, None)
        key = guessed or "application/octet-stream"

    icon = _icon_cache.get(key)
    if icon is None:
        icon = Gio.content_type_get_icon(key)
        _icon_cache[key] = icon
    return icon
