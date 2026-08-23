"""Copy / move / trash / extract, ported from Transfer.swift.

Runs the file work off the main thread and pauses to ask what to do whenever
the destination already has a file of the same name.

Threading model — the Linux counterpart of Swift's `Task.detached` plus
`withCheckedContinuation` (Transfer.swift:122-128, 233-238):

  * the whole `_execute` loop runs on one worker thread, so it keeps the
    straight-line shape of the Swift and stays readable against it;
  * progress reaches the UI through `GLib.idle_add`;
  * a conflict posts the dialog with `GLib.idle_add` and then blocks the worker
    on a `threading.Event` until the response comes back. The *worker* waits;
    the GTK main loop keeps running, so the progress bar animates and Cancel
    stays live. That is exactly the continuation's behaviour.

Nothing here imports a widget: the conflict dialog arrives as an injected
callable, which is what lets the whole engine be tested headlessly.
"""

from __future__ import annotations

import errno
import os
import shutil
import threading
import uuid
from dataclasses import dataclass, field

from gi.repository import Gio, GLib, GObject

from . import archive as archive_service
from . import paths

COPY = "copy"
MOVE = "move"

OVERWRITE = "overwrite"
SKIP = "skip"
KEEP_BOTH = "keep-both"
CANCEL = "cancel"

_CHUNK = 1 << 20  # 1 MiB, so Cancel responds inside a large file, not just between files


class Cancelled(Exception):
    """Raised inside the copy engine when the user cancels mid-file."""


@dataclass
class Progress:
    title: str
    current: str
    completed: int
    total: int

    @property
    def fraction(self) -> float:
        return 0.0 if self.total == 0 else self.completed / self.total


@dataclass
class PathPair:
    source: str
    target: str


@dataclass
class TransferOutcome:
    """What a transfer actually managed to do, which is what makes it undoable."""

    moved_pairs: list[PathPair] = field(default_factory=list)
    created_copies: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)


def verb(kind: str) -> str:
    return "Copying" if kind == COPY else "Moving"


def _plural(count: int, noun: str) -> str:
    return f"{count} {noun}" if count == 1 else f"{count} {noun}s"


def trash(path: str) -> None:
    """Moves one item to the XDG trash. Raises GLib.Error on failure.

    Never falls back to unlink: "delete" in this app has always meant "goes to
    the Trash, so you can still get it back", and a silent unlink would break
    that promise on exactly the filesystems where it matters (removable media
    with no .Trash-1000 directory).
    """
    Gio.File.new_for_path(path).trash(None)


class TransferController(GObject.Object):
    __gsignals__ = {
        # Emitted on the main thread whenever `progress` changes, including when
        # it becomes None at the end of a run.
        "progress-changed": (GObject.SignalFlags.RUN_FIRST, None, ()),
    }

    def __init__(self):
        super().__init__()
        self.progress: Progress | None = None
        # Set by the view: handler(source, target, respond) where respond is
        # called with (decision, apply_to_all).
        self.conflict_handler = None
        self._cancelled = threading.Event()
        self._blanket: str | None = None
        self._pending_response = None
        self._worker: threading.Thread | None = None

    @property
    def is_running(self) -> bool:
        return self.progress is not None

    def cancel(self) -> None:
        self._cancelled.set()
        # A dialog waiting for an answer must be released, or the worker parks
        # forever (Transfer.swift:53-56).
        respond = self._pending_response
        if respond is not None:
            respond(CANCEL, True)

    # --- public entry points ---------------------------------------------

    def run(self, kind: str, sources: list[str], destination: str, on_done) -> None:
        """Copies or moves `sources` into `destination`, then calls
        `on_done(outcome)` on the main thread.
        """
        self._start(lambda: self._execute(kind, sources, destination), on_done)

    def extract(self, archives: list[str], parent: str, on_done) -> None:
        """Each archive lands in its own folder beside the others, rather than
        spilling loose files into the destination (Transfer.swift:142-176).
        """
        self._start(lambda: self._execute_extract(archives, parent), on_done)

    def copy_out(
        self,
        entry_paths: list[str],
        archive: str,
        stripping_components: int,
        destination: str,
        on_done,
    ) -> None:
        """Copying out of an archive extracts to a staging folder first, then
        hands the real files to the normal copy path. A little more work than
        unpacking straight into the destination, but it means copying out gets
        the same conflict dialog, progress and undo as any other copy instead of
        silently overwriting whatever is already there (Transfer.swift:178-219).
        """
        self._start(
            lambda: self._execute_copy_out(
                entry_paths, archive, stripping_components, destination
            ),
            on_done,
        )

    # --- worker plumbing --------------------------------------------------

    def _start(self, work, on_done) -> None:
        if self._worker is not None and self._worker.is_alive():
            return
        self._cancelled.clear()
        self._blanket = None

        def body():
            try:
                outcome = work()
            except Exception as error:  # a crash here must not kill the app
                outcome = TransferOutcome(errors=[str(error)])
            self._worker = None
            GLib.idle_add(self._finish, outcome, on_done)

        self._worker = threading.Thread(target=body, daemon=True)
        self._worker.start()

    def _finish(self, outcome, on_done):
        self._set_progress(None)
        on_done(outcome)
        return GLib.SOURCE_REMOVE

    def _set_progress(self, progress: Progress | None) -> None:
        """Called from the worker as well as the main thread; the emission is
        always marshalled onto the main loop.
        """
        self.progress = progress
        GLib.idle_add(self._emit_progress)

    def _emit_progress(self):
        self.emit("progress-changed")
        return GLib.SOURCE_REMOVE

    def _advance(self, completed: int, current: str) -> None:
        if self.progress is not None:
            self.progress.completed = completed
            self.progress.current = current
            GLib.idle_add(self._emit_progress)

    def _ask_about_conflict(self, source: str, target: str) -> tuple[str, bool]:
        """Blocks this worker thread until the dialog answers. The main loop is
        untouched, so the UI stays live throughout.
        """
        if self.conflict_handler is None:
            return SKIP, True

        answered = threading.Event()
        result: dict = {}

        def respond(decision, apply_to_all):
            if answered.is_set():
                return
            result["decision"] = decision
            result["apply_to_all"] = apply_to_all
            self._pending_response = None
            answered.set()

        self._pending_response = respond

        def ask():
            # Cancel may have landed between the check and here.
            if self._cancelled.is_set():
                respond(CANCEL, True)
            else:
                self.conflict_handler(source, target, respond)
            return GLib.SOURCE_REMOVE

        if threading.current_thread() is threading.main_thread():
            ask()  # synchronous path, used by the tests
        else:
            GLib.idle_add(ask)

        answered.wait()
        return result.get("decision", CANCEL), result.get("apply_to_all", False)

    # --- the transfer itself (Transfer.swift:65-140) ----------------------

    def _execute(self, kind: str, sources: list[str], destination: str) -> TransferOutcome:
        outcome = TransferOutcome()
        if not sources:
            return outcome

        self._set_progress(
            Progress(
                title=f"{verb(kind)} {_plural(len(sources), 'item')}…",
                current="",
                completed=0,
                total=len(sources),
            )
        )

        for index, source in enumerate(sources):
            if self._cancelled.is_set():
                break
            self._advance(index, os.path.basename(source))

            target = os.path.join(destination, os.path.basename(source))

            if os.path.normpath(source) == os.path.normpath(target):
                # Copying a file into its own folder: silently make a numbered
                # duplicate. Moving it there is a no-op.
                if kind != COPY:
                    continue
                target = paths.unique_path(target)
            elif os.path.lexists(target):
                if self._blanket is not None:
                    decision = self._blanket
                else:
                    decision, apply_to_all = self._ask_about_conflict(source, target)
                    if apply_to_all:
                        self._blanket = decision

                if decision == CANCEL:
                    self._cancelled.set()
                    continue
                if decision == SKIP:
                    continue
                if decision == KEEP_BOTH:
                    target = paths.unique_path(target)
                elif decision == OVERWRITE:
                    # Trash rather than delete, so replacing a file is recoverable.
                    try:
                        trash(target)
                    except GLib.Error as error:
                        outcome.errors.append(
                            f"{os.path.basename(target)}: {error.message}"
                        )
                        continue

            # Putting a folder inside itself would recurse until the disk filled.
            if os.path.isdir(source) and paths.is_ancestor(source, destination):
                word = "copied" if kind == COPY else "moved"
                outcome.errors.append(
                    f"{os.path.basename(source)}: a folder cannot be {word} into itself"
                )
                continue

            try:
                if kind == COPY:
                    _copy_tree(source, target, self._cancelled)
                    outcome.created_copies.append(target)
                else:
                    _move(source, target, self._cancelled)
                    outcome.moved_pairs.append(PathPair(source=source, target=target))
            except Cancelled:
                # Leave no half-written file or folder behind.
                _discard(target)
                break
            except OSError as error:
                outcome.errors.append(
                    f"{os.path.basename(source)}: {error.strerror or error}"
                )

        self._advance(len(sources), "")
        return outcome

    def _execute_extract(self, archives: list[str], parent: str) -> TransferOutcome:
        outcome = TransferOutcome()
        if not archives:
            return outcome

        self._set_progress(
            Progress(
                title=f"Extracting {_plural(len(archives), 'archive')}…",
                current="",
                completed=0,
                total=len(archives),
            )
        )

        for index, path in enumerate(archives):
            if self._cancelled.is_set():
                break
            self._advance(index, os.path.basename(path))

            target = paths.unique_path(
                os.path.join(parent, archive_service.base_name(path))
            )
            try:
                archive_service.extract_all(path, target)
                outcome.created_copies.append(target)
            except (archive_service.ArchiveError, OSError) as error:
                outcome.errors.append(f"{os.path.basename(path)}: {error}")
                # An aborted extraction leaves a half-built folder behind.
                shutil.rmtree(target, ignore_errors=True)

        self._advance(len(archives), "")
        return outcome

    def _execute_copy_out(
        self,
        entry_paths: list[str],
        archive: str,
        stripping_components: int,
        destination: str,
    ) -> TransferOutcome:
        outcome = TransferOutcome()
        if not entry_paths:
            return outcome

        staging = os.path.join(paths.cache_dir(), f"staging-{uuid.uuid4()}")
        try:
            self._set_progress(
                Progress(
                    title=(
                        f"Reading {_plural(len(entry_paths), 'item')} "
                        f"from {os.path.basename(archive)}…"
                    ),
                    current="",
                    completed=0,
                    total=1,
                )
            )
            try:
                archive_service.extract_entries(
                    entry_paths, archive, staging, stripping_components
                )
            except (archive_service.ArchiveError, OSError) as error:
                outcome.errors.append(f"{os.path.basename(archive)}: {error}")
                return outcome

            try:
                staged = sorted(
                    os.path.join(staging, name) for name in os.listdir(staging)
                )
            except OSError:
                staged = []
            if not staged:
                outcome.errors.append(
                    f"Nothing was read out of {os.path.basename(archive)}."
                )
                return outcome

            # Hand the real files to the normal copy path, so conflicts, progress
            # and undo all behave as they would for any other copy.
            return self._execute(COPY, staged, destination)
        finally:
            shutil.rmtree(staging, ignore_errors=True)


# --- the copy engine ------------------------------------------------------
#
# FileManager.copyItem has no stdlib equivalent that is both recursive and
# cancellable, and Gio.File.copy refuses directories outright
# (G_IO_ERROR_WOULD_RECURSE), so the recursion is written out here.


def _discard(path: str) -> None:
    """Removes a partially written target after a cancel. Deliberately a real
    delete, not a trash: this is debris the user never saw, and filling their
    Trash with half-copied files would be worse than useless.
    """
    try:
        if os.path.islink(path) or os.path.isfile(path):
            os.unlink(path)
        elif os.path.isdir(path):
            shutil.rmtree(path, ignore_errors=True)
    except OSError:
        pass


def _copy_tree(source: str, target: str, cancelled: threading.Event) -> None:
    if cancelled.is_set():
        raise Cancelled

    if os.path.islink(source):
        os.symlink(os.readlink(source), target)
        return

    if os.path.isdir(source):
        os.mkdir(target)
        with os.scandir(source) as entries:
            for entry in entries:
                _copy_tree(entry.path, os.path.join(target, entry.name), cancelled)
        shutil.copystat(source, target, follow_symlinks=False)
        return

    with open(source, "rb") as reader, open(target, "wb") as writer:
        while True:
            if cancelled.is_set():
                raise Cancelled
            chunk = reader.read(_CHUNK)
            if not chunk:
                break
            writer.write(chunk)
    shutil.copystat(source, target, follow_symlinks=False)


def _move(source: str, target: str, cancelled: threading.Event) -> None:
    """Rename where possible; fall back to copy-then-delete across filesystems,
    which is what FileManager.moveItem does internally.
    """
    try:
        os.rename(source, target)
        return
    except OSError as error:
        if error.errno != errno.EXDEV:
            raise

    _copy_tree(source, target, cancelled)
    if os.path.isdir(source) and not os.path.islink(source):
        shutil.rmtree(source)
    else:
        os.unlink(source)
