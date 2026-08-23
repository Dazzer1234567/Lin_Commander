"""Bookmarks, top-bar links and app settings.

Ported from Bookmarks.swift. The two UserDefaults keys ("bookmarks.v1" and
"links.v1") become two JSON files under $XDG_CONFIG_HOME/lin-commander/, kept
separate for the reason the Swift gives at Bookmarks.swift:11-13: the top bar
starts empty and only ever holds what you put there, rather than inheriting the
default Home/Desktop/Documents set.
"""

from __future__ import annotations

import json
import os
import uuid
from dataclasses import dataclass, field

from gi.repository import GObject

from . import paths


@dataclass
class Bookmark:
    name: str
    path: str
    id: str = field(default_factory=lambda: str(uuid.uuid4()))

    def as_dict(self) -> dict:
        return {"id": self.id, "name": self.name, "path": self.path}

    @staticmethod
    def from_dict(raw: dict) -> "Bookmark | None":
        path = raw.get("path")
        name = raw.get("name")
        if not isinstance(path, str) or not isinstance(name, str) or not path:
            return None
        ident = raw.get("id")
        return Bookmark(
            name=name,
            path=path,
            id=ident if isinstance(ident, str) and ident else str(uuid.uuid4()),
        )


def _read_json(filename: str) -> dict | None:
    try:
        with open(os.path.join(paths.config_dir(), filename), encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        # A missing or corrupt config falls back to defaults rather than
        # stopping the app from starting.
        return None
    return data if isinstance(data, dict) else None


def _write_json(filename: str, data: dict) -> None:
    directory = paths.config_dir()
    try:
        os.makedirs(directory, exist_ok=True)
        target = os.path.join(directory, filename)
        temporary = target + ".tmp"
        with open(temporary, "w", encoding="utf-8") as handle:
            json.dump(data, handle, indent=2)
            handle.write("\n")
        # Atomic replace, so an interrupted write cannot truncate the real file.
        os.replace(temporary, target)
    except OSError:
        pass


class _Store(GObject.Object):
    """Shared list-of-bookmarks behaviour. Saves on every mutation, matching
    the Swift `@Published var items … didSet { save() }`.
    """

    __gsignals__ = {"changed": (GObject.SignalFlags.RUN_FIRST, None, ())}

    filename = ""

    def __init__(self):
        super().__init__()
        self.items: list[Bookmark] = self._load()

    def _load(self) -> list[Bookmark]:
        data = _read_json(self.filename)
        if data is None:
            return self._defaults()
        raw_items = data.get("items")
        if not isinstance(raw_items, list):
            return self._defaults()
        parsed = [Bookmark.from_dict(r) for r in raw_items if isinstance(r, dict)]
        return [b for b in parsed if b is not None]

    def _defaults(self) -> list[Bookmark]:
        return []

    def _changed(self) -> None:
        self.save()
        self.emit("changed")

    def save(self) -> None:
        _write_json(
            self.filename, {"version": 1, "items": [b.as_dict() for b in self.items]}
        )

    def contains(self, path: str) -> bool:
        target = os.path.normpath(path)
        return any(os.path.normpath(b.path) == target for b in self.items)

    def remove(self, bookmark: Bookmark) -> None:
        self.items = [b for b in self.items if b.id != bookmark.id]
        self._changed()

    def remove_all(self) -> None:
        self.items = []
        self._changed()

    def move(self, source_index: int, destination_index: int) -> None:
        if not 0 <= source_index < len(self.items):
            return
        destination_index = max(0, min(destination_index, len(self.items) - 1))
        item = self.items.pop(source_index)
        self.items.insert(destination_index, item)
        self._changed()


def _label_for(path: str) -> str:
    """The folder's own name, except at the root, which has none."""
    name = os.path.basename(os.path.normpath(path))
    return name if name and name != "/" else "Filesystem"


class LinkStore(_Store):
    """Folders pinned to the top bar with the Link button."""

    filename = "links.json"

    def add(self, path: str) -> bool:
        """Returns False when the folder is already linked, so the caller can
        say so (Bookmarks.swift:29-38).
        """
        path = os.path.normpath(path)
        if self.contains(path):
            return False
        self.items.append(Bookmark(name=_label_for(path), path=path))
        self._changed()
        return True


class BookmarkStore(_Store):
    filename = "bookmarks.json"

    def add(self, path: str) -> bool:
        path = os.path.normpath(path)
        if self.contains(path):
            return False
        self.items.append(Bookmark(name=_label_for(path), path=path))
        self._changed()
        return True

    def reset_to_defaults(self) -> None:
        self.items = self._defaults()
        self._changed()

    def _defaults(self) -> list[Bookmark]:
        """The Linux equivalents of the starter set at Bookmarks.swift:94-103,
        filtered to those that actually exist. `/` replaces `/Applications`,
        which has no counterpart here.
        """
        home = paths.home()
        candidates = [
            ("Home", home),
            ("Desktop", os.path.join(home, "Desktop")),
            ("Documents", os.path.join(home, "Documents")),
            ("Downloads", paths.downloads()),
            ("Filesystem", "/"),
        ]
        return [
            Bookmark(name=name, path=path)
            for name, path in candidates
            if os.path.isdir(path)
        ]


DEFAULT_SETTINGS = {
    "version": 1,
    # None means "let the launcher pick": $TERMINAL, then x-terminal-emulator.
    "terminal": None,
    "window": {"width": 1180, "height": 700},
}


class Settings:
    """Small non-bookmark preferences. Kept in its own file so a corrupt
    bookmark list cannot cost you your window size.
    """

    filename = "settings.json"

    def __init__(self):
        data = _read_json(self.filename) or {}
        self.terminal = data.get("terminal") or None
        window = data.get("window") if isinstance(data.get("window"), dict) else {}
        self.width = int(window.get("width") or DEFAULT_SETTINGS["window"]["width"])
        self.height = int(window.get("height") or DEFAULT_SETTINGS["window"]["height"])

    def save(self) -> None:
        _write_json(
            self.filename,
            {
                "version": 1,
                "terminal": self.terminal,
                "window": {"width": self.width, "height": self.height},
            },
        )
