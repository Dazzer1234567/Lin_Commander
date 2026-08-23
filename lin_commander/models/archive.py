"""Archive support, ported from ArchiveService.swift.

Leans entirely on `bsdtar` (Debian package `libarchive-tools`), the same binary
the macOS original drove. Its libarchive reads far more than zip — tar and its
compressed variants, 7z, iso, and rar read-only — so no third-party dependency
is needed. GNU tar is deliberately *not* a fallback: it cannot read zip or 7z,
and its listing format differs.
"""

from __future__ import annotations

import os
import subprocess
import threading
from dataclasses import dataclass

from .archive_index import ArchiveIndex

TOOL = "/usr/bin/bsdtar"

# Judged by extension. Sniffing magic bytes would be more accurate but means
# opening every file in the pane just to draw a list.
EXTENSIONS: frozenset[str] = frozenset({
    "zip", "jar", "war", "ipa", "cbz",
    "tar", "tgz", "tbz", "tbz2", "txz", "tzst",
    "gz", "bz2", "xz", "zst", "lz4",
    "7z", "rar", "cbr", "iso", "cpio", "ar", "lha", "lzh",
})


class ArchiveError(Exception):
    """Raised when bsdtar exits non-zero, carrying its first stderr line."""

    def __init__(self, message: str):
        super().__init__(message or "The archive could not be read.")


@dataclass(frozen=True)
class ArchiveEntry:
    name: str
    is_directory: bool
    # Immediate children, for folders. Nothing deeper is counted.
    child_count: int


@dataclass(frozen=True)
class ArchiveListing:
    top_level: list[ArchiveEntry]
    # Every path in the archive, however deep — for the "N in total" line.
    total_entries: int


def is_archive(path: str) -> bool:
    ext = os.path.splitext(path)[1].lstrip(".").lower()
    return ext in EXTENSIONS


def base_name(path: str) -> str:
    """Name to give the folder an archive is extracted into: "site.tar.gz"
    becomes "site", not "site.tar".
    """
    name = os.path.splitext(os.path.basename(path))[0]
    if name.lower().endswith(".tar"):
        name = name[:-4]
    return name or os.path.basename(path)


def list_top_level(archive: str) -> ArchiveListing:
    """Reads the table of contents without extracting anything, then collapses
    it to the top level: one row per first path component.
    """
    output = _run(["-tf", archive])

    files: set[str] = set()
    folder_children: dict[str, set[str]] = {}
    total = 0

    for raw_line in output.split("\n"):
        line = raw_line
        if line.startswith("./"):
            line = line[2:]
        if not line or line == ".":
            continue
        total += 1

        is_directory_entry = line.endswith("/")
        parts = [p for p in line.split("/") if p]
        if not parts:
            continue
        first = parts[0]

        if len(parts) == 1:
            if is_directory_entry:
                folder_children.setdefault(first, set())
            else:
                files.add(first)
        else:
            folder_children.setdefault(first, set()).add(parts[1])

    # A name that appears as both is a folder; the bare entry was its own record.
    files -= folder_children.keys()

    folders = [
        ArchiveEntry(name=name, is_directory=True, child_count=len(children))
        for name, children in folder_children.items()
    ]
    folders.sort(key=natural_key)
    plain_files = [
        ArchiveEntry(name=name, is_directory=False, child_count=0) for name in files
    ]
    plain_files.sort(key=natural_key)

    return ArchiveListing(top_level=folders + plain_files, total_entries=total)


# Full table of contents, cached per archive so re-entering one is instant. The
# cache key includes size and modification date, so editing an archive on disk
# invalidates it.
_index_cache: dict[str, tuple[str, ArchiveIndex]] = {}
_cache_lock = threading.Lock()


def index_of(archive: str) -> ArchiveIndex:
    try:
        st = os.stat(archive)
        stamp = f"{st.st_size}-{st.st_mtime}"
    except OSError:
        stamp = "0-0"

    with _cache_lock:
        cached = _index_cache.get(archive)
    if cached is not None and cached[0] == stamp:
        return cached[1]

    listing = _run(["-tvf", archive])
    built = ArchiveIndex(archive=archive, verbose_listing=listing)
    built.backfill(_plain_paths(archive))

    with _cache_lock:
        _index_cache[archive] = (stamp, built)
    return built


def _plain_paths(archive: str) -> dict[str, bool]:
    """Path -> is_directory from `-tf`, used to cross-check the `-tvf` parse.

    The nine-field verbose layout holds for zip, tar and 7z (covered by tests),
    but rar, iso and lha are harder to generate here and could in principle
    print a different shape. A path that `-tf` knows about but `-tvf` parsing
    lost would otherwise vanish from the pane with no error — so the plain
    listing is the ground truth for *which* entries exist, and the verbose one
    only supplies their size and date.
    """
    paths: dict[str, bool] = {}
    try:
        output = _run(["-tf", archive])
    except ArchiveError:
        return paths
    for line in output.split("\n"):
        if line.startswith("./"):
            line = line[2:]
        is_directory = line.endswith("/")
        line = line.rstrip("/")
        if line and line != ".":
            paths[line] = is_directory
    return paths


def forget(archive: str) -> None:
    """Drops a cached index, so a rebuilt archive is re-read next time."""
    with _cache_lock:
        _index_cache.pop(archive, None)


def extract_entries(
    paths: list[str], archive: str, into: str, stripping_components: int = 0
) -> None:
    """Copies entries out of an archive. `stripping_components` drops the inner
    folders the user has navigated through, so copying "src/main.py" while
    inside "src" lands "main.py" at the destination rather than rebuilding the
    tree.
    """
    if not paths:
        return
    os.makedirs(into, exist_ok=True)
    arguments = ["-x", "-f", archive, "-C", into]
    if stripping_components > 0:
        arguments += ["--strip-components", str(stripping_components)]
    arguments.append("--")
    arguments += paths
    _run(arguments)


def extract_all(archive: str, into: str) -> None:
    os.makedirs(into, exist_ok=True)
    _run(["-x", "-f", archive, "-C", into])


def natural_key(entry) -> tuple:
    """Approximates localizedStandardCompare: digit runs compare numerically so
    "file2" sorts before "file10", and case is ignored.
    """
    name = entry if isinstance(entry, str) else entry.name
    parts: list = []
    digits = ""
    for char in name:
        if char.isdigit():
            digits += char
        else:
            if digits:
                parts.append((0, int(digits), ""))
                digits = ""
            parts.append((1, 0, char.lower()))
    if digits:
        parts.append((0, int(digits), ""))
    return tuple(parts)


def _run(arguments: list[str]) -> str:
    # LC_ALL=C keeps bsdtar's -tvf month names English, which archive_index
    # parses against a fixed table.
    env = dict(os.environ, LC_ALL="C")
    try:
        completed = subprocess.run(
            [TOOL, *arguments],
            capture_output=True,
            env=env,
            check=False,
        )
    except FileNotFoundError:
        raise ArchiveError(
            "bsdtar is not installed. Run: sudo apt install libarchive-tools"
        ) from None

    if completed.returncode != 0:
        stderr = completed.stderr.decode("utf-8", "replace")
        first = stderr.split("\n")[0] if stderr else ""
        raise ArchiveError(first.replace("bsdtar: ", ""))
    return completed.stdout.decode("utf-8", "replace")
