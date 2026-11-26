"""Reading a folder, ordering it, and the text under a pane.

Ported from DAZ Commander's Services/DirectoryLister.cs. Kept free of any UI so
the rules can be tested directly. Paths are Linux paths: "/" separated and
compared case-sensitively.
"""

from __future__ import annotations

import os
import stat
from decimal import ROUND_HALF_UP, Decimal
from functools import cmp_to_key
from typing import Callable

from .file_item import Attr, FileItem, SortColumn, format_count, split_name


def default_parent(path: str) -> str | None:
    """The folder above `path`, or None at the root (nothing to go up to)."""
    tidy = path.rstrip("/")
    if not tidy:
        return None
    parent = os.path.dirname(tidy)
    return parent or None


def entry_details(path: str, name: str) -> tuple[bool, int, float, Attr] | None:
    """(is_directory, size, modified, attributes) for one entry, or None when it
    cannot be read at all.

    The LINK bit comes from lstat; directory, size and time follow the link. A
    broken symlink is a file of size 0 dated by the link itself.
    """
    try:
        lst = os.lstat(path)
    except OSError:
        return None

    attrs = Attr.NONE
    is_link = stat.S_ISLNK(lst.st_mode)
    st = lst
    if is_link:
        attrs |= Attr.LINK
        try:
            st = os.stat(path)
        except OSError:
            st = None  # broken link

    if name.startswith("."):
        attrs |= Attr.HIDDEN

    if st is None:
        return False, 0, lst.st_mtime, attrs

    is_dir = stat.S_ISDIR(st.st_mode)
    if is_dir:
        attrs |= Attr.DIRECTORY
    elif stat.S_ISREG(st.st_mode) and st.st_mode & 0o111:
        attrs |= Attr.EXECUTABLE

    try:
        if not os.access(path, os.W_OK):
            attrs |= Attr.READONLY
    except OSError:
        pass

    return is_dir, 0 if is_dir else st.st_size, st.st_mtime, attrs


def list_directory(
    path: str,
    show_hidden: bool,
    parent_of: Callable[[str], str | None] = default_parent,
) -> list[FileItem]:
    """Enumerates a folder. Runs off the UI thread; icons are attached by the
    caller once the items are back on the main loop. Entries that cannot be read
    are skipped; a folder that cannot be opened raises OSError.
    """
    items: list[FileItem] = []

    if (parent := parent_of(path)) is not None:
        items.append(FileItem.parent(parent))

    with os.scandir(path) as entries:
        for entry in entries:
            name = entry.name
            if not show_hidden and name.startswith("."):
                continue

            details = entry_details(entry.path, name)
            if details is None:
                continue
            is_dir, size, modified, attrs = details

            # Total Commander splits name and extension, but only for files.
            display, ext = split_name(name, is_dir)
            items.append(
                FileItem(
                    full_path=entry.path,
                    file_name=name,
                    display_name=display,
                    extension=ext,
                    is_directory=is_dir,
                    size=size,
                    modified=modified,
                    attributes=attrs,
                )
            )

    return items


# ---------------------------------------------------------------- ordering


def natural_compare(a: str, b: str) -> int:
    """Emulates Windows' StrCmpLogicalW, the order Explorer uses: case is
    ignored and runs of digits compare by value, so "file9" < "file10".

    Non-digit characters compare by their case-folded code point (Windows uses
    the locale's collation here; for file names the difference rarely shows).
    Equal numbers with different leading zeros fall through to the rest of the
    string and finally to the zero count, so the order stays total.
    """
    i = j = 0
    la, lb = len(a), len(b)
    zeros = 0
    while i < la and j < lb:
        ca, cb = a[i], b[j]
        if "0" <= ca <= "9" and "0" <= cb <= "9":
            si = i
            while i < la and "0" <= a[i] <= "9":
                i += 1
            sj = j
            while j < lb and "0" <= b[j] <= "9":
                j += 1
            na, nb = int(a[si:i]), int(b[sj:j])
            if na != nb:
                return -1 if na < nb else 1
            if not zeros:
                zeros = (j - sj) - (i - si)  # fewer leading zeros sorts first
            continue
        fa, fb = ca.casefold(), cb.casefold()
        if fa != fb:
            return -1 if fa < fb else 1
        i += 1
        j += 1
    if i < la:
        return 1
    if j < lb:
        return -1
    if zeros:
        return -1 if zeros > 0 else 1
    return 0


def _cmp(x, y) -> int:
    return (x > y) - (x < y)


def _ordinal(a: str, b: str) -> int:
    """string.CompareOrdinal: UTF-16 code unit order (same as code points for
    the attribute text, which is ASCII)."""
    return _cmp(a, b)


def sort_items(items: list[FileItem], column: SortColumn, descending: bool) -> None:
    """Sorts in place: ".." pinned first, then directories, then files, both
    regardless of direction. Descending reverses the column comparison, name
    tie-break included, exactly as the C# does.
    """

    def compare(a: FileItem, b: FileItem) -> int:
        if a.is_parent:
            return 0 if b.is_parent else -1
        if b.is_parent:
            return 1
        if a.is_directory != b.is_directory:
            return -1 if a.is_directory else 1

        if column == SortColumn.NAME:
            r = natural_compare(a.file_name, b.file_name)
        elif column == SortColumn.EXTENSION:
            r = natural_compare(a.extension, b.extension)
        elif column == SortColumn.SIZE:
            r = _cmp(a.size, b.size)
        elif column == SortColumn.DATE:
            r = _cmp(a.modified, b.modified)
        elif column == SortColumn.ATTRIBUTES:
            r = _ordinal(a.attr_text, b.attr_text)
        else:
            r = 0

        if r == 0 and column != SortColumn.NAME:
            r = natural_compare(a.file_name, b.file_name)
        return -r if descending else r

    items.sort(key=cmp_to_key(compare))


# ---------------------------------------------------------------- status text


def _plural(count: int, noun: str) -> str:
    return f"1 {noun}" if count == 1 else f"{format_count(count)} {noun}s"


def summarize(
    files: int,
    dirs: int,
    total_bytes: int,
    marked_files: int,
    marked_dirs: int,
    marked_bytes: int,
) -> str:
    """The line under a pane: what the folder holds, then what is marked in it.
    Shown side by side so marking never hides the folder totals.

    Sizes count files only: a folder's own size would mean walking it, so marked
    folders are counted but add nothing to the bytes, which is why they are
    named separately.
    """
    line = f"{_plural(files, 'file')}, {_plural(dirs, 'dir')}  —  {format_bytes(total_bytes)}"

    if marked_files + marked_dirs == 0:
        return line

    if marked_dirs == 0:
        what = _plural(marked_files, "file")
    elif marked_files == 0:
        what = _plural(marked_dirs, "dir")
    else:
        what = f"{_plural(marked_files, 'file')} + {_plural(marked_dirs, 'dir')}"

    return f"{line}   ·   selected {what}  —  {format_bytes(marked_bytes)}"


def format_bytes(n: int) -> str:
    """"1,023 B" below 1024, otherwise one optional decimal: "1.5 K", "1 M".
    Rounds half away from zero like .NET's "0.#" format."""
    units = ["B", "K", "M", "G", "T"]
    v = float(n)
    u = 0
    while v >= 1024 and u < len(units) - 1:
        v /= 1024
        u += 1
    if u == 0:
        return f"{format_count(n)} B"
    text = str(Decimal(v).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP))
    if text.endswith(".0"):
        text = text[:-2]
    return f"{text} {units[u]}"


# ---------------------------------------------------------------- paths as typed


def same_folder(a: str, b: str) -> bool:
    """Whether two paths name the same folder. Compared as text rather than
    resolved: this decides where to put a cursor, which is not worth touching
    the disk for. Case-sensitive, as Linux paths are."""

    def tidy(path: str) -> str:
        path = path.strip()
        trimmed = path.rstrip("/")
        return trimmed if trimmed or not path else "/"

    return tidy(a) == tidy(b)


def landing(
    target: str, first_name: str, single: bool, target_is_folder: bool
) -> tuple[str, str] | None:
    """Where a copy or move will have put its first item: (folder to look in,
    name to look for). None when that cannot be worked out from what was typed.
    """
    target = target.strip()
    if not target:
        return None

    # An existing folder takes the items under their own names.
    if target_is_folder:
        return target, first_name

    # One item going to a path that is not a folder is a copy-and-rename.
    if single:
        folder = os.path.dirname(target)
        name = os.path.basename(target)
        return None if not folder or not name else (folder, name)

    # Several items: the folder is made on the way, and they keep their names.
    return target, first_name
