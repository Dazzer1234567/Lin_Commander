"""What a running file operation reports, and the one question it asks back.

Ported from DAZ Commander's Interop/FileOpProgress.cs. Kept free of any UI so
the engines do not depend on the window that happens to be showing them.

Every method is called from the operation's own worker thread, never the GTK
main thread, so an implementation has to marshal (GLib.idle_add) before it
touches anything on screen.
"""

from __future__ import annotations


class FileOpProgress:
    """Base class and null implementation: every call is accepted and ignored."""

    def started(self) -> None:
        """The engine has started work. Called once, before anything else."""

    def item_started(self, name: str) -> None:
        """A new entry is being copied, moved, deleted, packed or unpacked."""

    def item_finished(self) -> None:
        """An entry has been finished, successfully or not."""

    def advanced(self, fraction: float) -> None:
        """How far along the whole operation is, from 0 to 1."""

    def finished(self) -> None:
        """The engine has stopped, whether it finished, failed or was cancelled."""

    @property
    def cancel_requested(self) -> bool:
        """Asked before each entry, and between chunks of a large one. Once
        true the engine stops."""
        return False


class Part(FileOpProgress):
    """One piece's share of a larger job reported to a single progress box.
    Its start and finish are the whole job's business and are not passed on:
    the box would close after the first piece.
    """

    def __init__(self, whole: FileOpProgress | None, start: float, share: float):
        self._whole = whole
        self._start = start
        self._share = share

    @property
    def cancel_requested(self) -> bool:
        return bool(self._whole and self._whole.cancel_requested)

    def item_started(self, name: str) -> None:
        if self._whole:
            self._whole.item_started(name)

    def item_finished(self) -> None:
        if self._whole:
            self._whole.item_finished()

    def advanced(self, fraction: float) -> None:
        if self._whole:
            self._whole.advanced(self._start + fraction * self._share)
