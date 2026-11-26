"""Folder and file choosers that answer synchronously, the way WPF's
OpenFolderDialog / OpenFileDialog did, so ported code can use the result on
the next line. Gtk.FileDialog is asynchronous; a nested main loop waits for it.
"""

from __future__ import annotations

import os

from gi.repository import Gio, GLib, Gtk


def _run(start, finish) -> str | None:
    loop = GLib.MainLoop()
    result: dict = {}

    def done(dialog, outcome):
        try:
            chosen = finish(dialog, outcome)
            result["path"] = chosen.get_path() if chosen is not None else None
        except GLib.Error:
            result["path"] = None
        loop.quit()

    start(done)
    loop.run()
    return result.get("path")


def choose_folder(owner: Gtk.Window | None, title: str, initial: str | None = None) -> str | None:
    """A folder, or None if the user backed out."""
    dialog = Gtk.FileDialog(title=title, modal=True)
    if initial and os.path.isdir(initial):
        dialog.set_initial_folder(Gio.File.new_for_path(initial))
    return _run(
        lambda done: dialog.select_folder(owner, None, done),
        lambda d, outcome: d.select_folder_finish(outcome),
    )


def choose_file(owner: Gtk.Window | None, title: str, initial_folder: str | None = None,
                filters: list[tuple[str, list[str]]] | None = None) -> str | None:
    """A file, or None. `filters` is [(name, ["*.ico", "*.svg"]), ...]."""
    dialog = Gtk.FileDialog(title=title, modal=True)
    if initial_folder and os.path.isdir(initial_folder):
        dialog.set_initial_folder(Gio.File.new_for_path(initial_folder))
    if filters:
        store = Gio.ListStore(item_type=Gtk.FileFilter)
        for name, patterns in filters:
            file_filter = Gtk.FileFilter()
            file_filter.set_name(name)
            for pattern in patterns:
                file_filter.add_pattern(pattern)
                if pattern != "*":
                    file_filter.add_pattern(pattern.upper())
            store.append(file_filter)
        dialog.set_filters(store)
    return _run(
        lambda done: dialog.open(owner, None, done),
        lambda d, outcome: d.open_finish(outcome),
    )
