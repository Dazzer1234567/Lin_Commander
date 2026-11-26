"""Find Files, following Total Commander.

Ported from DAZ Commander's Services/FileSearch.cs. Kept free of any UI so the
matching rules can be tested on their own.
"""

from __future__ import annotations

import io
import os
import re
import stat
import threading
from dataclasses import dataclass
from enum import Enum
from typing import Callable

from .file_item import FileItem
from .lister import entry_details
from .rename_engine import dotnet_regex


class SizeComparison(Enum):
    """How the size of a file is compared against the figure given."""

    ANY = 0
    AT_LEAST = 1
    AT_MOST = 2
    EXACTLY = 3


@dataclass
class SearchCriteria:
    # File masks, separated by spaces, semicolons or commas; anything after a
    # "|" is excluded instead: "*.py;*.ui | *_test.py".
    masks: str = ""
    # Folders to look in, separated by semicolons.
    where: str = ""
    recursive: bool = True
    # Text the file must contain. Empty searches on name alone.
    text: str = ""
    case_sensitive: bool = False
    whole_words: bool = False
    use_regex: bool = False
    # Inverts the text test: find the files that do not contain it.
    not_containing: bool = False
    size_rule: SizeComparison = SizeComparison.ANY
    # The figure size_rule compares against, in bytes.
    size_bytes: int = 0
    # Only files changed on or after / on or before these (epoch seconds).
    modified_after: float | None = None
    modified_before: float | None = None
    include_hidden: bool = False

    @property
    def roots(self) -> list[str]:
        """The folders to start from, one per entry, blanks dropped."""
        return [r.strip() for r in self.where.split(";") if r.strip()]


class FileMask:
    """Turns a Total Commander mask line into a test for one file name."""

    def __init__(self, masks: str, case_sensitive: bool = False):
        self._include: list[re.Pattern] = []
        self._exclude: list[re.Pattern] = []

        # Everything after the first "|" is what to leave out.
        bar = masks.find("|")
        wanted = masks if bar < 0 else masks[:bar]
        unwanted = "" if bar < 0 else masks[bar + 1 :]

        self._include = [self._compile(p, case_sensitive) for p in self._split(wanted)]
        self._exclude = [self._compile(p, case_sensitive) for p in self._split(unwanted)]

        # "*" and "*.*" are how everything is usually written, and mean the same as nothing.
        if len(self._include) == 1 and wanted.strip() in ("*", "*.*"):
            self._include.clear()

    @property
    def matches_everything(self) -> bool:
        """True when the line named nothing, in which case every name matches."""
        return not self._include

    def matches(self, name: str) -> bool:
        if any(r.search(name) for r in self._exclude):
            return False
        return self.matches_everything or any(r.search(name) for r in self._include)

    @staticmethod
    def _split(line: str) -> list[str]:
        return [p.strip() for p in re.split(r"[; ,]", line) if p.strip()]

    @staticmethod
    def _compile(pattern: str, case_sensitive: bool) -> re.Pattern:
        # A mask with no wildcard is a piece of the name to look for, not the
        # whole name: "report" finds "Q3 report final.doc", as in Total Commander.
        if "*" not in pattern and "?" not in pattern:
            pattern = "*" + pattern + "*"

        parts = ["^"]
        for ch in pattern:
            if ch == "*":
                parts.append(".*")
            elif ch == "?":
                parts.append(".")
            else:
                parts.append(re.escape(ch))
        parts.append("$")
        return re.compile("".join(parts), 0 if case_sensitive else re.IGNORECASE)


# Byte-order marks, longest first so UTF-32 LE is not taken for UTF-16 LE.
_BOMS = (
    (b"\xff\xfe\x00\x00", "utf-32-le"),
    (b"\x00\x00\xfe\xff", "utf-32-be"),
    (b"\xef\xbb\xbf", "utf-8"),
    (b"\xff\xfe", "utf-16-le"),
    (b"\xfe\xff", "utf-16-be"),
)


class TextMatcher:
    """Finds the text inside one file, whatever encoding it turns out to be in."""

    def __init__(self, criteria: SearchCriteria):
        self._criteria = criteria
        self._pattern: re.Pattern | None = None

        text = criteria.text
        if not text:
            return

        flags = 0 if criteria.case_sensitive else re.IGNORECASE
        pattern = dotnet_regex(text) if criteria.use_regex else re.escape(text)

        # Word boundaries only mean anything beside a word character; wrapping a
        # pattern that starts with punctuation in \b would match nothing at all.
        if criteria.whole_words and not criteria.use_regex:
            if text[0].isalnum() or text[0] == "_":
                pattern = r"\b" + pattern
            if text[-1].isalnum() or text[-1] == "_":
                pattern += r"\b"

        try:
            self._pattern = re.compile(pattern, flags)
        except re.error:
            self._pattern = None  # a regex the user is still halfway through typing

    @property
    def wanted(self) -> bool:
        return self._pattern is not None

    def accepts(self, path: str) -> bool:
        """Whether the file passes the text test, "not containing" included.
        Anything that cannot be read (or is not a regular file, such as a FIFO
        that would block) counts as not matching rather than stopping the search."""
        if self._pattern is None:
            return True
        try:
            found = self._contains(path)
        except OSError:
            return False
        return not found if self._criteria.not_containing else found

    def _contains(self, path: str) -> bool:
        with open(path, "rb") as raw:
            if not stat.S_ISREG(os.fstat(raw.fileno()).st_mode):
                raise OSError("not a regular file")
            head = raw.read(4)
            encoding, skip = "utf-8", 0
            for bom, name in _BOMS:
                if head.startswith(bom):
                    encoding, skip = name, len(bom)
                    break
            raw.seek(skip)
            # Universal newlines split on \r, \n and \r\n, as StreamReader.ReadLine does.
            reader = io.TextIOWrapper(raw, encoding=encoding, errors="replace", newline=None)
            for line in reader:
                if self._pattern.search(line.rstrip("\n")):
                    return True
        return False


# ---------------------------------------------------------------- the walk


def run(
    criteria: SearchCriteria,
    found: Callable[[FileItem], None],
    cancel: threading.Event,
    scanning: Callable[[str], None] | None = None,
) -> None:
    """Runs the search, calling `found` for each hit as it turns up, so a long
    search fills its list as it goes rather than all at the end."""
    mask = FileMask(criteria.masks)
    text = TextMatcher(criteria)

    for root in criteria.roots:
        if cancel.is_set():
            return
        _walk(root, criteria, mask, text, found, cancel, scanning)


def _walk(root, criteria, mask, text, found, cancel, scanning) -> None:
    """Depth first, each subfolder searched where it is met, like the C#
    recursion; done with a stack so a deep tree cannot exhaust Python's
    recursion limit. Symlinked folders are not followed, to avoid loops."""
    stack: list[list[os.DirEntry]] = []

    def enter(folder: str) -> None:
        if scanning is not None:
            scanning(folder)
        try:
            with os.scandir(folder) as it:
                entries = list(it)
        except OSError:
            return  # a folder we may not read is skipped, not fatal
        entries.reverse()
        stack.append(entries)

    if cancel.is_set():
        return
    enter(root)

    while stack:
        if cancel.is_set():
            return
        entries = stack[-1]
        if not entries:
            stack.pop()
            continue
        entry = entries.pop()

        if entry.name.startswith(".") and not criteria.include_hidden:
            continue

        try:
            if entry.is_dir(follow_symlinks=False):
                if criteria.recursive:
                    if cancel.is_set():
                        return
                    enter(entry.path)
                continue
            if entry.is_symlink() and entry.is_dir():
                continue  # a link to a folder is neither walked nor a file
        except OSError:
            continue

        details = entry_details(entry.path, entry.name)
        if details is None:
            continue
        _, size, modified, attrs = details

        if not mask.matches(entry.name):
            continue
        if not size_matches(criteria, size):
            continue
        if not date_matches(criteria, modified):
            continue
        if not text.accepts(entry.path):
            continue

        found(_file_item_for(entry.path, entry.name, size, modified, attrs))


def size_matches(criteria: SearchCriteria, size: int) -> bool:
    rule = criteria.size_rule
    if rule == SizeComparison.AT_LEAST:
        return size >= criteria.size_bytes
    if rule == SizeComparison.AT_MOST:
        return size <= criteria.size_bytes
    if rule == SizeComparison.EXACTLY:
        return size == criteria.size_bytes
    return True


def date_matches(criteria: SearchCriteria, mtime: float) -> bool:
    if criteria.modified_after is not None and mtime < criteria.modified_after:
        return False
    if criteria.modified_before is not None and mtime > criteria.modified_before:
        return False
    return True


def _file_item_for(path: str, name: str, size: int, modified: float, attrs) -> FileItem:
    """Split as .NET's FileInfo.Extension does: the last dot always splits, so
    ".bashrc" shows as name "" with extension "bashrc", as in the C#."""
    dot = name.rfind(".")
    extension = name[dot + 1 :] if dot >= 0 else ""
    return FileItem(
        full_path=path,
        file_name=name,
        display_name=name[:dot] if extension else name,
        extension=extension,
        is_directory=False,
        size=size,
        modified=modified,
        attributes=attrs,
    )
