"""Table of contents for an archive, parsed from `bsdtar -tvf`.

Ported from ArchiveIndex.swift. The parsing rules are load-bearing and are kept
line for line: libarchive prints the same nine-field layout for zip, tar and 7z,
and the path in the last field may itself contain spaces.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from datetime import datetime

# Stands in for Swift's Date.distantPast: a sentinel the UI renders as "—".
DISTANT_PAST = float("-inf")


@dataclass(frozen=True)
class ArchiveNode:
    """One entry inside an archive, as read from the table of contents."""

    path: str  # full path inside the archive, no trailing slash
    name: str
    is_directory: bool
    size: int
    modified: float  # POSIX timestamp, or DISTANT_PAST


class ArchiveIndex:
    """The whole table of contents, bucketed by parent directory so any folder
    in the archive can be listed instantly once the index is built.

    Built from `bsdtar -tvf`, which reads the archive's directory without
    extracting a byte. That is what makes browsing feel immediate even on a
    large archive — the cost is one listing, not an unpack.
    """

    def __init__(self, archive: str, verbose_listing: str):
        self.archive = archive

        nodes: dict[str, ArchiveNode] = {}  # path -> node
        directories: set[str] = set()

        for line in verbose_listing.split("\n"):
            parsed = parse_line(line)
            if parsed is None:
                continue
            if parsed.is_directory:
                directories.add(parsed.path)
            nodes[parsed.path] = parsed

            # Some archives omit entries for intermediate folders, so synthesise
            # every ancestor of every path rather than trusting the listing.
            components = [c for c in parsed.path.split("/") if c][:-1]
            prefix = ""
            for component in components:
                prefix = component if not prefix else prefix + "/" + component
                directories.add(prefix)
                if prefix not in nodes:
                    nodes[prefix] = ArchiveNode(
                        path=prefix,
                        name=component,
                        is_directory=True,
                        size=0,
                        modified=parsed.modified,
                    )

        # Anything recorded as a directory wins over a same-named file entry.
        for path in directories:
            existing = nodes.get(path)
            if existing is not None and not existing.is_directory:
                nodes[path] = ArchiveNode(
                    path=path,
                    name=existing.name,
                    is_directory=True,
                    size=0,
                    modified=existing.modified,
                )

        buckets: dict[str, list[ArchiveNode]] = {}
        for node in nodes.values():
            parent = node.path.rsplit("/", 1)[0] if "/" in node.path else ""
            buckets.setdefault(parent, []).append(node)
        # Make sure every directory has a bucket, even when empty.
        for path in directories:
            buckets.setdefault(path, [])

        self._children_by_parent = buckets

    def backfill(self, known: dict[str, bool]) -> int:
        """Adds entries that `bsdtar -tf` reported but `-tvf` parsing did not
        recover, so an unexpected verbose layout costs a size and a date rather
        than making files invisible. Returns how many were rescued.

        Ancestors are synthesised for the rescued paths too, on the same rule
        the constructor uses.
        """
        seen = {node.path for nodes in self._children_by_parent.values() for node in nodes}
        missing = [path for path in known if path not in seen]
        if not missing:
            return 0

        # A path with children is a directory whatever the listing claimed.
        parents = {p.rsplit("/", 1)[0] for p in known if "/" in p}

        rescued = 0
        for path in missing:
            components = [c for c in path.split("/") if c]
            prefix = ""
            for depth, component in enumerate(components):
                prefix = component if not prefix else prefix + "/" + component
                if prefix in seen:
                    continue
                is_last = depth == len(components) - 1
                is_directory = (not is_last) or known.get(prefix, False) or prefix in parents
                parent = prefix.rsplit("/", 1)[0] if "/" in prefix else ""
                node = ArchiveNode(
                    path=prefix,
                    name=component,
                    is_directory=is_directory,
                    size=0,
                    modified=DISTANT_PAST,
                )
                self._children_by_parent.setdefault(parent, []).append(node)
                if is_directory:
                    self._children_by_parent.setdefault(prefix, [])
                seen.add(prefix)
                rescued += 1
        return rescued

    def children(self, parent: str) -> list[ArchiveNode]:
        """"" is the archive root; otherwise a path like "proj/src"."""
        return self._children_by_parent.get(parent, [])

    def contains_directory(self, path: str) -> bool:
        return path == "" or path in self._children_by_parent

    @property
    def total_entries(self) -> int:
        return sum(len(v) for v in self._children_by_parent.values())


def parse_line(line: str) -> ArchiveNode | None:
    """`drwxr-xr-x  0 daz  wheel  0 Aug 19 13:37 proj/src/main.swift`

    The layout is fixed by libarchive across zip, tar and 7z: mode, links,
    owner, group, size, then a three-field date, then the path — which may
    itself contain spaces, so only the first eight fields are split off.
    """
    fields = line.split(maxsplit=8)
    if len(fields) != 9:
        return None

    mode = fields[0]
    is_directory = mode.startswith("d")
    try:
        size = int(fields[4])
    except ValueError:
        size = 0
    modified = _parse_date(fields[5], fields[6], fields[7])

    path = fields[8]
    if path.startswith("./"):
        path = path[2:]
    path = path.rstrip("/")
    if not path or path == ".":
        return None

    name = path.rsplit("/", 1)[1] if "/" in path else path
    return ArchiveNode(
        path=path, name=name, is_directory=is_directory, size=size, modified=modified
    )


def _parse_date(month: str, day: str, year_or_time: str) -> float:
    """Listings show "Aug 19 13:37" for recent entries and "Aug 19 2024" for old
    ones. Month names are always English regardless of locale, so the formats are
    matched against a fixed table rather than through the C library's locale.
    """
    month_number = _MONTHS.get(month.lower()[:3])
    if month_number is None:
        return DISTANT_PAST
    try:
        day_number = int(day)
    except ValueError:
        return DISTANT_PAST

    try:
        if ":" in year_or_time:
            hour, minute = year_or_time.split(":", 1)
            year = datetime.now().year
            parsed = datetime(year, month_number, day_number, int(hour), int(minute))
        else:
            parsed = datetime(int(year_or_time), month_number, day_number)
    except ValueError:
        return DISTANT_PAST
    return parsed.timestamp()


_MONTHS = {
    name: number
    for number, name in enumerate(
        ["jan", "feb", "mar", "apr", "may", "jun",
         "jul", "aug", "sep", "oct", "nov", "dec"],
        start=1,
    )
}
