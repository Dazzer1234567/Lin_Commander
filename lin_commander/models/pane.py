"""One pane: where it is pointed, what it is showing, and what is marked.

Ported from PaneModel.swift. Holds the GTK list models but no widgets, so it
can be built and driven headlessly — which is what the tests do.

The model chain replaces the computed `items` array at PaneModel.swift:113-122:

    Gio.ListStore          all rows, as read from disk or the archive index
      -> Gtk.FilterListModel   hidden-file toggle and the filter box
      -> Gtk.SortListModel     folders-first, then the clicked column
      -> Gtk.MultiSelection    the cursor
"""

from __future__ import annotations

import os
import uuid
from dataclasses import dataclass

from gi.repository import Gio, GLib, GObject, Gtk

from . import archive as archive_service
from . import file_item, paths

LEFT = "left"
RIGHT = "right"


def other_side(side: str) -> str:
    return RIGHT if side == LEFT else LEFT


@dataclass(frozen=True)
class PaneLocation:
    """Where a pane is pointed.

    Archives are browsed in place from their table of contents rather than
    unpacked, so a location is either a real folder or a path inside an archive.
    Python has no sum types; `archive is None` is the discriminant.
    """

    folder: str | None = None
    archive: str | None = None
    inner: str = ""  # inner == "" is the archive root

    @staticmethod
    def for_folder(path: str) -> "PaneLocation":
        return PaneLocation(folder=os.path.normpath(path))

    @staticmethod
    def for_archive(archive: str, inner: str = "") -> "PaneLocation":
        return PaneLocation(archive=archive, inner=inner)

    @property
    def is_inside_archive(self) -> bool:
        return self.archive is not None

    @property
    def enclosing_folder(self) -> str:
        """The real folder this location lives in — the folder itself, or the
        one holding the archive. Used for bookmarks, Reveal and Terminal Here.
        """
        if self.archive is not None:
            return os.path.dirname(self.archive)
        return self.folder or "/"

    @property
    def title(self) -> str:
        if self.archive is not None:
            if not self.inner:
                return os.path.basename(self.archive)
            return self.inner.rsplit("/", 1)[-1]
        return os.path.basename(self.folder or "/") or "/"


@dataclass(frozen=True)
class Crumb:
    """One breadcrumb: what to show, and where clicking it goes."""

    label: str
    target: PaneLocation
    is_archive: bool


class DirectoryWatcher:
    """Watches a directory and fires a coalesced callback when its contents
    change, so a copy landing in one pane shows up in the other without a manual
    refresh. The 250 ms trailing delay matches PaneModel.swift:21.
    """

    def __init__(self, path: str, on_change):
        self._on_change = on_change
        self._pending = 0
        self._monitor = None
        try:
            self._monitor = Gio.File.new_for_path(path).monitor_directory(
                Gio.FileMonitorFlags.WATCH_MOVES, None
            )
        except GLib.Error:
            # An unreadable or vanished directory simply goes unwatched, exactly
            # as the Swift returned nil from its failable initialiser.
            return
        self._monitor.set_rate_limit(0)  # we do our own coalescing
        self._monitor.connect("changed", self._changed)

    def _changed(self, *_args):
        if self._pending:
            return
        self._pending = GLib.timeout_add(250, self._fire)

    def _fire(self):
        self._pending = 0
        self._on_change()
        return GLib.SOURCE_REMOVE

    def cancel(self):
        if self._pending:
            GLib.source_remove(self._pending)
            self._pending = 0
        if self._monitor is not None:
            self._monitor.cancel()
            self._monitor = None


def _dirs_first(a, b, _data):
    """Folders always sort above files, Finder-style; the column sort applies
    within each group (PaneModel.swift:120-121).
    """
    if a.navigable == b.navigable:
        return Gtk.Ordering.EQUAL
    return Gtk.Ordering.SMALLER if a.navigable else Gtk.Ordering.LARGER


def _by_name(a, b, _data):
    if a.collation_key == b.collation_key:
        return Gtk.Ordering.EQUAL
    return Gtk.Ordering.SMALLER if a.collation_key < b.collation_key else Gtk.Ordering.LARGER


class PaneModel(GObject.Object):
    __gsignals__ = {
        "location-changed": (GObject.SignalFlags.RUN_FIRST, None, ()),
        "marks-changed": (GObject.SignalFlags.RUN_FIRST, None, ()),
        "contents-changed": (GObject.SignalFlags.RUN_FIRST, None, ()),
    }

    def __init__(self, directory: str, side: str = LEFT):
        super().__init__()
        self.side = side
        self.location = PaneLocation.for_folder(directory)

        self.marked: set[str] = set()
        self.filter_text = ""
        self.filter_visible = False
        self.show_hidden = False
        self.load_error: str | None = None

        self._back: list[PaneLocation] = []
        self._forward: list[PaneLocation] = []
        self._watcher: DirectoryWatcher | None = None
        self._archive_index = None

        self.store = Gio.ListStore(item_type=file_item.FileItem)

        self._filter = Gtk.CustomFilter.new(self._matches, None)
        self.filter_model = Gtk.FilterListModel(model=self.store, filter=self._filter)

        # The column sorter is appended by the view once the ColumnView exists;
        # until then this slot is empty and contributes no ordering. Keeping the
        # slot separate is what lets this class stay widget-free.
        self.column_sorter_slot = Gtk.MultiSorter()
        sorter = Gtk.MultiSorter()
        sorter.append(Gtk.CustomSorter.new(_dirs_first, None))
        sorter.append(self.column_sorter_slot)
        # Clicking one header three times makes GTK unset sorting entirely, at
        # which point the column sorter reports every pair equal and the list
        # would fall back to raw readdir order. This keeps it stable.
        sorter.append(Gtk.CustomSorter.new(_by_name, None))

        self.sort_model = Gtk.SortListModel(model=self.filter_model, sorter=sorter)
        self.selection_model = Gtk.MultiSelection(model=self.sort_model)

        self.reload()
        self._start_watching()

    def attach_column_sorter(self, sorter: Gtk.Sorter) -> None:
        """Called once by the view with `column_view.get_sorter()`."""
        self.column_sorter_slot.append(sorter)

    # --- where we are (PaneModel.swift:98-108) ----------------------------

    @property
    def writable_directory(self) -> str | None:
        """The folder new files can be written into. None inside an archive,
        which is what every write path checks before doing anything.
        """
        return self.location.folder

    @property
    def is_inside_archive(self) -> bool:
        return self.location.is_inside_archive

    @property
    def directory(self) -> str:
        """The folder this pane relates to — for bookmarks, Reveal, Terminal."""
        return self.location.enclosing_folder

    # --- derived state ----------------------------------------------------

    def _matches(self, item, _data) -> bool:
        if not self.show_hidden and item.is_hidden:
            return False
        needle = self.filter_text.strip()
        if needle:
            return needle.casefold() in item.name.casefold()
        return True

    def refilter(self) -> None:
        self._filter.changed(Gtk.FilterChange.DIFFERENT)
        self.emit("contents-changed")

    @property
    def items(self) -> list:
        """The visible rows, in display order."""
        return [self.sort_model[i] for i in range(self.sort_model.get_n_items())]

    @property
    def all_items(self) -> list:
        return [self.store[i] for i in range(self.store.get_n_items())]

    def selected_indices(self) -> list[int]:
        bitset = self.selection_model.get_selection()
        valid, iterator, value = Gtk.BitsetIter.init_first(bitset)
        result = []
        while valid:
            result.append(value)
            valid, value = iterator.next()
        return result

    @property
    def selected_items(self) -> list:
        total = self.sort_model.get_n_items()
        return [self.sort_model[i] for i in self.selected_indices() if i < total]

    @property
    def selection(self) -> set[str]:
        return {item.path for item in self.selected_items}

    @property
    def marked_items(self) -> list:
        return [item for item in self.items if item.path in self.marked]

    @property
    def operation_targets(self) -> list:
        """What a command should act on: everything marked, or the row under the
        cursor when nothing is marked (PaneModel.swift:130-132).

        This is the single most-used behaviour in the app.
        """
        return self.selected_items if not self.marked else self.marked_items

    @property
    def selected_size(self) -> int:
        return sum(0 if i.navigable else i.size for i in self.selected_items)

    @property
    def marked_size(self) -> int:
        return sum(0 if i.navigable else i.size for i in self.marked_items)

    # --- the cursor -------------------------------------------------------

    def select_paths(self, wanted: set[str]) -> None:
        items = self.items
        selected = Gtk.Bitset.new_empty()
        for index, item in enumerate(items):
            if item.path in wanted:
                selected.add(index)
        mask = Gtk.Bitset.new_range(0, len(items)) if items else Gtk.Bitset.new_empty()
        self.selection_model.set_selection(selected, mask)

    def select_index(self, index: int) -> None:
        if 0 <= index < self.sort_model.get_n_items():
            self.selection_model.select_item(index, True)

    def select_all(self) -> None:
        self.selection_model.select_all()

    def deselect_all(self) -> None:
        self.selection_model.unselect_all()

    def invert_selection(self) -> None:
        current = set(self.selected_indices())
        total = self.sort_model.get_n_items()
        inverted = Gtk.Bitset.new_empty()
        for index in range(total):
            if index not in current:
                inverted.add(index)
        mask = Gtk.Bitset.new_range(0, total) if total else Gtk.Bitset.new_empty()
        self.selection_model.set_selection(inverted, mask)

    def select_item_named(self, name: str) -> None:
        for item in self.all_items:
            if item.name == name:
                self.select_paths({item.path})
                return

    # --- marks (PaneModel.swift:137-167) ----------------------------------

    def toggle_mark(self) -> None:
        """Space toggles the mark on whatever the cursor covers. Marking is
        all-or-nothing across the cursor so a repeated press always reverses the
        previous one.
        """
        selection = self.selection
        if not selection:
            return
        if selection <= self.marked:
            self.marked -= selection
        else:
            self.marked |= selection
        self._marks_updated()

    def mark_range(self, index: int) -> None:
        """Shift-click: mark everything from the cursor down (or up) to the row
        clicked, and leave the cursor on that row. The anchor is wherever the
        cursor currently sits, so successive shift-clicks extend from the last
        one rather than from the original click.
        """
        rows = self.items
        if not 0 <= index < len(rows):
            return
        selected = self.selected_indices()
        anchor = selected[0] if len(selected) == 1 else index
        low, high = min(anchor, index), max(anchor, index)
        self.marked |= {row.path for row in rows[low : high + 1]}
        self._marks_updated()
        self.select_paths({rows[index].path})

    def mark_all(self) -> None:
        self.marked = {item.path for item in self.items}
        self._marks_updated()

    def unmark_all(self) -> None:
        self.marked = set()
        self._marks_updated()

    def invert_marks(self) -> None:
        self.marked = {item.path for item in self.items} ^ self.marked
        self._marks_updated()

    def _marks_updated(self) -> None:
        """Mirrors the mark set onto the row objects, which is what makes the
        cells repaint. set_marked only notifies on a real change, so a sweep
        over an unchanged store is silent.
        """
        for item in self.all_items:
            item.set_marked(item.path in self.marked)
        self.emit("marks-changed")

    # --- breadcrumbs (PaneModel.swift:187-217) ----------------------------

    @property
    def crumbs(self) -> list[Crumb]:
        """The trail from `/` to here. Inside an archive it runs through the real
        folders, then the archive itself, then the path within it — so the bar
        reads as one continuous route rather than showing a synthetic path.
        """
        folders = []
        path = self.location.enclosing_folder
        while True:
            folders.append(path)
            if path == "/":
                break
            parent = os.path.dirname(path)
            if parent == path:
                break
            path = parent
        folders.reverse()

        result = [
            Crumb(
                label="Filesystem" if folder == "/" else os.path.basename(folder),
                target=PaneLocation.for_folder(folder),
                is_archive=False,
            )
            for folder in folders
        ]

        if self.location.archive is not None:
            archive = self.location.archive
            result.append(
                Crumb(
                    label=os.path.basename(archive),
                    target=PaneLocation.for_archive(archive, ""),
                    is_archive=True,
                )
            )
            prefix = ""
            for part in [p for p in self.location.inner.split("/") if p]:
                prefix = part if not prefix else prefix + "/" + part
                result.append(
                    Crumb(
                        label=part,
                        target=PaneLocation.for_archive(archive, prefix),
                        is_archive=False,
                    )
                )
        return result

    # --- loading (PaneModel.swift:221-252) --------------------------------

    def reload(self) -> None:
        previous_selection = self.selection
        rows: list = []

        if self.location.archive is None:
            self._archive_index = None
            try:
                rows = self._read_folder(self.location.folder)
                self.load_error = None
            except GLib.Error as error:
                self.load_error = error.message
            except OSError as error:
                self.load_error = error.strerror or str(error)
        else:
            try:
                index = self._archive_index or archive_service.index_of(
                    self.location.archive
                )
                self._archive_index = index
                rows = [
                    file_item.from_archive_node(node, self.location.archive)
                    for node in index.children(self.location.inner)
                ]
                self.load_error = None
            except (archive_service.ArchiveError, OSError) as error:
                self.load_error = str(error)

        # One splice means one items-changed emission, so the list does not flicker.
        self.store.splice(0, self.store.get_n_items(), rows)

        valid = {row.path for row in rows}
        self.marked &= valid
        self._marks_updated()
        self.select_paths(previous_selection & valid)
        self.emit("contents-changed")

    def _read_folder(self, directory: str) -> list:
        enumerator = Gio.File.new_for_path(directory).enumerate_children(
            file_item.QUERY_ATTRIBUTES,
            Gio.FileQueryInfoFlags.NOFOLLOW_SYMLINKS,
            None,
        )
        rows = []
        while True:
            info = enumerator.next_file(None)
            if info is None:
                break
            rows.append(file_item.from_file_info(info, directory))
        enumerator.close(None)
        return rows

    def _start_watching(self) -> None:
        """Only real folders are watched; an archive's contents cannot change
        under us while we are reading its table of contents.
        """
        if self._watcher is not None:
            self._watcher.cancel()
            self._watcher = None
        if self.location.folder is not None:
            self._watcher = DirectoryWatcher(self.location.folder, self.reload)

    # --- navigation (PaneModel.swift:266-336) -----------------------------

    def go(self, target: PaneLocation, record_history: bool = True, select: str | None = None) -> None:
        if target == self.location:
            return
        if target.folder is not None and not os.path.isdir(target.folder):
            return

        if record_history:
            self._back.append(self.location)
            self._forward.clear()

        # Leaving an archive entirely drops its index; moving about within one
        # keeps it.
        if self.location.archive != target.archive:
            self._archive_index = None

        self.location = target
        self.filter_text = ""
        self.marked = set()
        self.reload()
        self.select_paths({select} if select else set())
        self._start_watching()
        self.emit("location-changed")

    def navigate(self, path: str, record_history: bool = True, select: str | None = None) -> None:
        self.go(PaneLocation.for_folder(path), record_history=record_history, select=select)

    def enter_archive(self, path: str) -> None:
        self.go(PaneLocation.for_archive(path, ""))

    @property
    def can_go_up(self) -> bool:
        if self.location.archive is not None:
            return True  # the archive itself is always above us
        return self.location.folder != "/"

    @property
    def can_go_back(self) -> bool:
        return bool(self._back)

    @property
    def can_go_forward(self) -> bool:
        return bool(self._forward)

    def go_up(self) -> None:
        if self.location.archive is None:
            folder = self.location.folder
            if folder == "/":
                return
            self.go(PaneLocation.for_folder(os.path.dirname(folder)), select=folder)
            return

        archive, inner = self.location.archive, self.location.inner
        if not inner:
            # Out of the archive, landing on it in its own folder.
            self.go(
                PaneLocation.for_folder(os.path.dirname(archive)), select=archive
            )
        else:
            parts = [p for p in inner.split("/") if p]
            leaving = "/".join(parts)
            parts.pop()
            self.go(
                PaneLocation.for_archive(archive, "/".join(parts)),
                select=archive + "/" + leaving,
            )

    def go_back(self) -> None:
        if not self._back:
            return
        previous = self._back.pop()
        self._forward.append(self.location)
        self.go(previous, record_history=False)

    def go_forward(self) -> None:
        if not self._forward:
            return
        following = self._forward.pop()
        self._back.append(self.location)
        self.go(following, record_history=False)

    # --- opening (PaneModel.swift:341-388) --------------------------------

    def open(self, wanted: list[str] | set[str]) -> None:
        """Enter folders and archives; hand anything else to the desktop. Files
        inside an archive are extracted to a temporary copy first, since there
        is nothing on disk to open.
        """
        wanted = set(wanted)
        targets = [item for item in self.items if item.path in wanted]

        if len(targets) == 1:
            only = targets[0]
            if only.navigable:
                if self.location.archive is not None:
                    self.go(
                        PaneLocation.for_archive(
                            self.location.archive, only.archive_path or ""
                        )
                    )
                else:
                    self.go(PaneLocation.for_folder(only.path))
                return
            # A plain archive sitting in a real folder: step inside it.
            if not only.is_virtual and archive_service.is_archive(only.path):
                self.enter_archive(only.path)
                return

        for item in targets:
            if item.navigable:
                continue
            if item.is_virtual:
                self._open_virtual(item)
            else:
                launch(item.path)

    def _open_virtual(self, item) -> None:
        """Extracts one entry to a temporary folder and opens that copy. Edits
        to it do not travel back into the archive, which is why it is
        deliberately a throwaway location.
        """
        archive = self.location.archive
        if archive is None or not item.archive_path:
            return
        temp = os.path.join(paths.cache_dir(), "preview", str(uuid.uuid4()))
        depth = len([p for p in self.location.inner.split("/") if p])
        try:
            archive_service.extract_entries(
                [item.archive_path], archive, temp, depth
            )
            launch(os.path.join(temp, item.name))
        except (archive_service.ArchiveError, OSError) as error:
            self.load_error = str(error)
            self.emit("contents-changed")


def launch(path: str) -> None:
    """Opens a file with the desktop's default application — the counterpart of
    NSWorkspace.shared.open (PaneModel.swift:365).
    """
    try:
        Gio.AppInfo.launch_default_for_uri(Gio.File.new_for_path(path).get_uri(), None)
    except GLib.Error:
        # No handler registered for this type; nothing useful to do, and the Mac
        # version was equally silent.
        pass
