"""The two panes and every file command, ported from AppState.swift.

Holds models only — no widgets. Dialogs arrive as injected callables (the
`ask_*` attributes), which is what keeps the whole command surface testable
without a display and mirrors how the Swift routed everything through
`sheet: SheetKind?`.
"""

from __future__ import annotations

import os

from gi.repository import Gio, GLib, GObject

from . import archive as archive_service
from . import bookmarks as bookmark_stores
from . import paths, shell, transfer
from .pane import LEFT, PaneModel, other_side
from .transfer import COPY, MOVE, TransferController

UNDO_LIMIT = 20

# Refusal messages, kept word for word from the Swift so the app explains itself
# the same way it always did.
ARCHIVE_DESTINATION = (
    "The other pane is inside an archive. Archives here are read-only, "
    "so nothing can be written into one."
)
ARCHIVE_SOURCE_MOVE = (
    "Items inside an archive can be copied out, but not moved or deleted."
)
ARCHIVE_NO_EXTRACT_TARGET = (
    "The other pane is inside an archive, so there is nowhere to extract to."
)
ARCHIVE_NO_DELETE = (
    "Items inside an archive cannot be deleted. Extract the archive first."
)
ARCHIVE_NO_RENAME = (
    "Items inside an archive cannot be renamed. Extract the archive first."
)
ARCHIVE_NO_NEW_FOLDER = "A folder cannot be created inside an archive."
ARCHIVE_NO_LINK = (
    "A folder inside an archive cannot be pinned, because it only exists "
    "while the archive is open."
)


class UndoableAction:
    """The last thing you did, stored as whatever is needed to reverse it."""

    MOVE = "move"
    COPY = "copy"
    RENAME = "rename"

    def __init__(self, kind, pairs=None, created=None, source=None, target=None):
        self.kind = kind
        self.pairs = pairs or []
        self.created = created or []
        self.source = source
        self.target = target

    @property
    def label(self) -> str:
        if self.kind == self.MOVE:
            count = len(self.pairs)
            return "Move" if count == 1 else f"Move of {count} Items"
        if self.kind == self.COPY:
            count = len(self.created)
            return "Copy" if count == 1 else f"Copy of {count} Items"
        return "Rename"


class AppState(GObject.Object):
    __gsignals__ = {
        # Anything that could change a menu item's enabled state.
        "changed": (GObject.SignalFlags.RUN_FIRST, None, ()),
        "errors": (GObject.SignalFlags.RUN_FIRST, None, (object,)),
        "active-side-changed": (GObject.SignalFlags.RUN_FIRST, None, ()),
        # The split lives in the window's Gtk.Paned, so Fit is a request rather
        # than something the state can carry out itself.
        "fit-panes": (GObject.SignalFlags.RUN_FIRST, None, ()),
    }

    def __init__(self, left_start: str | None = None, right_start: str | None = None):
        super().__init__()

        home = paths.home()
        downloads = paths.downloads()
        if left_start is None:
            left_start = home
        if right_start is None:
            right_start = downloads if os.path.isdir(downloads) else home

        self.left = PaneModel(left_start, side=LEFT)
        self.right = PaneModel(right_start, side="right")
        self.active_side = LEFT

        self.bookmarks = bookmark_stores.BookmarkStore()
        self.links = bookmark_stores.LinkStore()
        self.settings = bookmark_stores.Settings()
        self.transfer = TransferController()

        self.undo_stack: list[UndoableAction] = []

        # Injected by the window. Each takes what the dialog needs plus a
        # callback to invoke with the answer.
        self.ask_new_folder = None
        self.ask_rename = None
        self.ask_trash = None
        self.ask_peek = None

        # Menu items read pane and bookmark state, so republish when either
        # changes (AppState.swift:75-84).
        for pane in (self.left, self.right):
            pane.connect("location-changed", self._child_changed)
            pane.connect("marks-changed", self._child_changed)
            pane.connect("contents-changed", self._child_changed)
        for store in (self.bookmarks, self.links):
            store.connect("changed", self._child_changed)
        self.transfer.connect("progress-changed", self._child_changed)
        for pane in (self.left, self.right):
            pane.selection_model.connect("selection-changed", self._child_changed)

    def _child_changed(self, *_args):
        self.emit("changed")

    # --- panes ------------------------------------------------------------

    @property
    def active(self) -> PaneModel:
        return self.left if self.active_side == LEFT else self.right

    @property
    def inactive(self) -> PaneModel:
        return self.right if self.active_side == LEFT else self.left

    def pane(self, side: str) -> PaneModel:
        return self.left if side == LEFT else self.right

    def set_active_side(self, side: str) -> None:
        if side != self.active_side:
            self.active_side = side
            self.emit("active-side-changed")
            self.emit("changed")

    def toggle_active_side(self) -> None:
        self.set_active_side(other_side(self.active_side))

    def swap_panes(self) -> None:
        """Swapping carries the whole location, so a pane browsing an archive
        keeps browsing it after the swap.
        """
        left_location, right_location = self.left.location, self.right.location
        self.left.go(right_location)
        self.right.go(left_location)

    def sync_other_pane_to_active(self) -> None:
        self.inactive.go(self.active.location)

    def fit_panes(self) -> None:
        """Gives both panes the same width."""
        self.emit("fit-panes")

    def refresh_both(self) -> None:
        self.left.reload()
        self.right.reload()

    def report(self, errors) -> None:
        if errors:
            self.emit("errors", list(errors))

    # --- file commands ----------------------------------------------------

    @property
    def operands(self) -> list:
        """The rows a command should act on: whatever is marked with the space
        bar, falling back to the row under the cursor.
        """
        return self.active.operation_targets

    def copy_to_other_pane(self) -> None:
        self._run_transfer(COPY)

    def move_to_other_pane(self) -> None:
        self._run_transfer(MOVE)

    def _run_transfer(self, kind: str) -> None:
        if self.transfer.is_running:
            return
        destination = self.inactive.writable_directory
        if destination is None:
            self.report([ARCHIVE_DESTINATION])
            return

        if self.active.is_inside_archive:
            if kind != COPY:
                self.report([ARCHIVE_SOURCE_MOVE])
                return
            self._copy_out_of_archive(destination)
            return

        sources = [item.path for item in self.operands]
        if not sources:
            return

        source_pane, target_pane = self.active, self.inactive

        def done(outcome):
            source_pane.reload()
            target_pane.reload()
            self._record(outcome)
            self.report(outcome.errors)

        self.transfer.run(kind, sources, destination, done)

    def _copy_out_of_archive(self, destination: str) -> None:
        """Copies whatever is marked out of the archive the active pane is
        browsing.
        """
        location = self.active.location
        if location.archive is None:
            return
        entry_paths = [i.archive_path for i in self.operands if i.archive_path]
        if not entry_paths:
            return
        depth = len([p for p in location.inner.split("/") if p])
        target_pane = self.inactive

        def done(outcome):
            target_pane.reload()
            self._record(outcome)
            self.report(outcome.errors)

        self.transfer.copy_out(entry_paths, location.archive, depth, destination, done)

    def handle_drop(self, dropped: list[str], side: str) -> bool:
        """Dropping onto a pane moves the files into the folder that pane is
        showing (AppState.swift:170-199).
        """
        if self.transfer.is_running:
            return False
        destination = self.pane(side).writable_directory
        if destination is None:
            return False
        origin = self.pane(other_side(side))

        # Finder-style: dragging one row of a multi-row selection drags them all.
        sources = list(dropped)
        origin_selection = origin.selection
        if (
            len(sources) == 1
            and len(origin_selection) > 1
            and sources[0] in origin_selection
        ):
            sources = [item.path for item in origin.selected_items]

        # A file already living in the destination has nowhere to go.
        sources = [
            s
            for s in sources
            if os.path.normpath(os.path.dirname(s)) != os.path.normpath(destination)
        ]
        if not sources:
            return False

        def done(outcome):
            self.refresh_both()
            self._record(outcome)
            self.report(outcome.errors)

        self.transfer.run(MOVE, sources, destination, done)
        return True

    # --- archives ---------------------------------------------------------

    @property
    def selected_archives(self) -> list:
        return [
            item
            for item in self.operands
            if not item.is_virtual and archive_service.is_archive(item.path)
        ]

    @property
    def can_extract(self) -> bool:
        return bool(self.selected_archives) and not self.transfer.is_running

    @property
    def archive_to_peek(self):
        """Peeking only makes sense for one archive at a time."""
        archives = self.selected_archives
        return archives[0] if len(archives) == 1 else None

    def peek_archive(self) -> None:
        archive = self.archive_to_peek
        if archive is not None and self.ask_peek is not None:
            self.ask_peek(archive)

    def extract_to_other_pane(self) -> None:
        archives = [item.path for item in self.selected_archives]
        if not archives or self.transfer.is_running:
            return
        destination = self.inactive.writable_directory
        if destination is None:
            self.report([ARCHIVE_NO_EXTRACT_TARGET])
            return

        def done(outcome):
            self.refresh_both()
            # Extraction only creates things, so undo removes them — exactly
            # what the copy case already does.
            if outcome.created_copies:
                self._push(
                    UndoableAction(UndoableAction.COPY, created=outcome.created_copies)
                )
            self.report(outcome.errors)

        self.transfer.extract(archives, destination, done)

    # --- trash / rename / new folder --------------------------------------

    def request_trash(self) -> None:
        items = self.operands
        if not items:
            return
        if self.active.is_inside_archive:
            self.report([ARCHIVE_NO_DELETE])
            return
        if self.ask_trash is not None:
            self.ask_trash(items, self.perform_trash)

    def perform_trash(self, items: list) -> None:
        errors = []
        for item in items:
            try:
                transfer.trash(item.path)
            except GLib.Error as error:
                errors.append(f"{item.name}: {error.message}")
        self.active.deselect_all()
        self.refresh_both()
        self.report(errors)

    def request_rename(self) -> None:
        items = self.operands
        if not items:
            return
        item = items[0]
        if item.is_virtual:
            self.report([ARCHIVE_NO_RENAME])
            return
        if self.ask_rename is not None:
            self.ask_rename(item, self.perform_rename)

    def perform_rename(self, item, new_name: str) -> None:
        trimmed = new_name.strip()
        if not trimmed or trimmed == item.name or "/" in trimmed:
            return
        destination = os.path.join(os.path.dirname(item.path), trimmed)
        try:
            Gio.File.new_for_path(item.path).move(
                Gio.File.new_for_path(destination), Gio.FileCopyFlags.NONE, None, None
            )
        except GLib.Error as error:
            self.report([f"Rename failed: {error.message}"])
            return
        self._push(
            UndoableAction(UndoableAction.RENAME, source=item.path, target=destination)
        )
        self.active.reload()
        self.active.select_item_named(trimmed)

    def request_new_folder(self) -> None:
        if self.active.writable_directory is None:
            self.report([ARCHIVE_NO_NEW_FOLDER])
            return
        if self.ask_new_folder is not None:
            self.ask_new_folder(self.active.directory, self.perform_new_folder)

    def perform_new_folder(self, name: str) -> None:
        trimmed = name.strip()
        if not trimmed or "/" in trimmed:
            return
        folder = self.active.writable_directory
        if folder is None:
            self.report([ARCHIVE_NO_NEW_FOLDER])
            return
        try:
            # Non-recursive, matching withIntermediateDirectories: false.
            Gio.File.new_for_path(os.path.join(folder, trimmed)).make_directory(None)
        except GLib.Error as error:
            self.report([f"Could not create folder: {error.message}"])
            return
        self.active.reload()
        self.active.select_item_named(trimmed)

    # --- shell hooks ------------------------------------------------------

    def reveal_in_file_manager(self) -> None:
        targets = [item.path for item in self.operands]
        error = shell.reveal(targets, self.active.directory)
        if error:
            self.report([error])

    def open_terminal_here(self) -> None:
        error = shell.open_terminal(self.active.directory, self.settings.terminal)
        if error:
            self.report([error])

    def bookmark_active_directory(self) -> None:
        self.bookmarks.add(self.active.directory)

    def link_active_directory(self) -> None:
        """Pins the folder the active pane is currently showing to the top bar."""
        folder = self.active.writable_directory
        if folder is None:
            self.report([ARCHIVE_NO_LINK])
            return
        self.links.add(folder)

    def toggle_hidden(self) -> None:
        """Both panes follow the same setting, as on the Mac (App.swift:164-167)."""
        wanted = not self.active.show_hidden
        for pane in (self.left, self.right):
            pane.show_hidden = wanted
            pane.refilter()
        self.emit("changed")

    # --- clipboard (AppState.swift:386-412) -------------------------------

    def copy_selected_names(self) -> None:
        """Just the names, one per line. Falls back to the name of the folder
        the pane is showing when nothing is selected.
        """
        items = self.operands
        shell.set_clipboard(
            "\n".join(i.name for i in items)
            if items
            else os.path.basename(self.active.directory)
        )

    def copy_selected_full_paths(self) -> None:
        """Absolute paths from the disk root."""
        items = self.operands
        shell.set_clipboard(
            "\n".join(i.path for i in items) if items else self.active.directory
        )

    # --- undo (AppState.swift:325-384) ------------------------------------

    @property
    def can_undo(self) -> bool:
        return bool(self.undo_stack)

    @property
    def undo_label(self) -> str:
        return self.undo_stack[-1].label if self.undo_stack else ""

    def _record(self, outcome) -> None:
        if outcome.moved_pairs:
            self._push(
                UndoableAction(UndoableAction.MOVE, pairs=list(outcome.moved_pairs))
            )
        if outcome.created_copies:
            self._push(
                UndoableAction(UndoableAction.COPY, created=list(outcome.created_copies))
            )

    def _push(self, action: UndoableAction) -> None:
        self.undo_stack.append(action)
        if len(self.undo_stack) > UNDO_LIMIT:
            self.undo_stack.pop(0)
        self.emit("changed")

    def undo_last(self) -> None:
        if not self.undo_stack:
            return
        action = self.undo_stack.pop()
        errors: list[str] = []

        if action.kind == UndoableAction.RENAME:
            errors += self._put_back(action.target, action.source)
        elif action.kind == UndoableAction.MOVE:
            for pair in reversed(action.pairs):
                errors += self._put_back(pair.target, pair.source)
        else:
            # The copies are the only new thing, so undoing means removing them.
            # Trash rather than delete, in case the undo itself was a mistake.
            for path in action.created:
                if not os.path.lexists(path):
                    continue
                try:
                    transfer.trash(path)
                except GLib.Error as error:
                    errors.append(f"{os.path.basename(path)}: {error.message}")

        self.refresh_both()
        self.emit("changed")
        self.report(errors)

    def _put_back(self, current: str, original: str) -> list[str]:
        """Moves a file back where it came from, refusing to clobber anything
        that has appeared at the original location in the meantime.
        """
        if not os.path.lexists(current):
            return [
                f"{os.path.basename(current)}: not where it was left, "
                "so it was not put back"
            ]
        if os.path.lexists(original):
            return [
                f"{os.path.basename(original)}: something else is already "
                "at the original location"
            ]
        try:
            Gio.File.new_for_path(current).move(
                Gio.File.new_for_path(original), Gio.FileCopyFlags.NONE, None, None
            )
            return []
        except GLib.Error as error:
            return [f"{os.path.basename(current)}: {error.message}"]
