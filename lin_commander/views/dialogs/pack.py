"""Pack files, after Total Commander's: where the archive goes, and its boxes for
path names, subdirectories, moving and separate archives.

Ported from DAZ Commander's Dialogs/PackWindow. Zip is the only packer there is,
so its list of packers is left out, and with it the boxes that belong to the
others.
"""

from __future__ import annotations

import dataclasses
import os
from dataclasses import dataclass

from gi.repository import GLib, Gtk

from ...models import zip_packer
from ...models.file_item import FileItem
from ...models.zip_packer import CompressionLevel, PackOptions
from .. import ui
from .base import Dialog, warn
from .pickers import choose_folder


@dataclass
class PackRequest:
    """What the dialog was closed with: the archive to make, and how."""

    archive: str
    options: PackOptions


_LEVELS: list[tuple[str, CompressionLevel]] = [
    ("Normal", CompressionLevel.OPTIMAL),
    ("Fastest", CompressionLevel.FASTEST),
    ("Best, and slowest", CompressionLevel.SMALLEST),
    ("None, only stored", CompressionLevel.STORED),
]

# The dialog reopens with the boxes as they were left. Not the last two: a move
# takes the originals away, and has to be asked for each time.
_last = PackOptions()


class PackWindow(Dialog):
    def __init__(self, owner, items: list[FileItem], folder: str, name: str):
        super().__init__(owner, "Pack files", width=680)
        self._folder = folder
        self._name = name
        self._ready = False

        box = ui.vbox(0)
        ui.margins(box, 16, 16, 16, 16)

        prompt = (f'Pack "{items[0].file_name}" to the zip file:' if len(items) == 1
                  else f"Pack {len(items):,} selected items to the zip file:")
        prompt_label = ui.label(prompt, wrap=True)
        prompt_label.set_max_width_chars(1)  # wrap to the window's width, not widen it
        ui.margins(prompt_label, 0, 0, 0, 8)
        box.append(prompt_label)

        self.archive_box = ui.entry(os.path.join(folder, name + ".zip"), mono=True, padded=True)
        self.archive_box.set_hexpand(True)
        self.archive_box.connect("changed", lambda *_: self._changed())
        browse = ui.button("Browse...", width=100, focusable=True,
                           tooltip="Choose the folder the zip file goes in", on_click=self._browse)
        ui.margins(browse, 8, 0, 0, 0)
        box.append(ui.hbox(0, self.archive_box, browse))

        # The boxes are Total Commander's, in its order and its words.
        options = ui.hbox(0)
        ui.margins(options, 0, 18, 0, 0)
        checks = ui.vbox(0)
        checks.set_hexpand(True)
        self.paths_box = ui.check("Also pack path names (only recursed)", _last.keep_paths,
                                  on_toggle=self._changed)
        self.recurse_box = ui.check("Recursively pack subdirectories", _last.recurse,
                                    on_toggle=self._changed)
        self.move_box = ui.check("Move to archive", on_toggle=self._changed)
        self.separate_box = ui.check("Create separate archives, one per selected file/dir",
                                     on_toggle=self._changed)
        checks.append(self.paths_box)
        for widget in (self.recurse_box, self.move_box, self.separate_box):
            ui.margins(widget, 0, 9, 0, 0)
            checks.append(widget)
        options.append(checks)

        level_column = ui.vbox(0)
        ui.margins(level_column, 24, 0, 0, 0)
        level_label = ui.label("Compression", css=("lc-dim",))
        ui.margins(level_label, 0, 0, 0, 4)
        level_column.append(level_label)
        selected = next((i for i, (_n, level) in enumerate(_LEVELS) if level == _last.level), 0)
        self.level_box = ui.dropdown([n for n, _l in _LEVELS], selected, width=170, height=28)
        self.level_box.set_valign(Gtk.Align.START)
        level_column.append(self.level_box)
        options.append(level_column)
        box.append(options)

        # What the boxes as they stand will do, a line to each. Room is kept for
        # the most there can be, three, so the window does not change height.
        self.note = ui.label("", css=("lc-dim", "lc-small"), ellipsize=True)
        self.note.set_yalign(0.0)
        self.note.set_max_width_chars(1)
        ui.size(self.note, -1, 48)
        ui.margins(self.note, 0, 16, 0, 0)
        box.append(self.note)

        ok = ui.button("OK", width=100, focusable=True, on_click=self._ok)
        cancel = ui.button("Cancel", width=100, focusable=True, on_click=lambda: self.finish(None))
        self.set_default_button(ok)
        row = self.buttons_row(ok, cancel)
        ui.margins(row, 0, 12, 0, 0)
        box.append(row)
        self.set_child(box)

        def focus(*_):
            # the name alone, which is the part most often changed
            self.archive_box.grab_focus()
            text_length = len(self.archive_box.get_text())
            start = max(0, text_length - len(name) - len(".zip"))
            GLib.idle_add(lambda: (self.archive_box.select_region(start, start + len(name)), False)[1])

        self.connect("map", focus)

        self._ready = True
        self._show_what_will_happen()

    def gather(self) -> PackOptions:
        return PackOptions(
            keep_paths=self.paths_box.get_active(),
            recurse=self.recurse_box.get_active(),
            move=self.move_box.get_active(),
            separate=self.separate_box.get_active(),
            level=_LEVELS[max(0, min(self.level_box.get_selected(), len(_LEVELS) - 1))][1],
        )

    # ================= As the boxes change =================

    def _changed(self):
        if self._ready:
            self._show_what_will_happen()

    def _show_what_will_happen(self):
        options = self.gather()

        # "only recursed": there are no paths to keep when no folder is gone into
        self.paths_box.set_sensitive(options.recurse)

        notes = []
        # Kept to a line: a path spelled out here would push the notes after it out of sight.
        if options.separate:
            notes.append("Each file and folder gets a zip file of its own, named after it, "
                         "in the folder given above.")
        if not options.recurse:
            notes.append("Folders are left out: only the files picked are packed.")
        elif not options.keep_paths:
            notes.append("Files from inside folders all go in at the top of the zip file, "
                         "without their folders.")
        if options.move:
            notes.append("Once packed, the originals go to the Trash.")

        self.note.set_text("\n".join(notes))

    def _browse(self):
        typed = zip_packer.resolve(self.archive_box.get_text(), self._folder, self._name)[0]
        start = self._folder if typed is None else (os.path.dirname(typed) or self._folder)

        chosen = choose_folder(self, "Put the zip file in", start if os.path.isdir(start) else None)
        if chosen is None:
            return

        # the folder changes; the name that was typed stays
        self.archive_box.set_text(os.path.join(
            chosen, self._name + ".zip" if typed is None else os.path.basename(typed)))

    def _ok(self):
        global _last
        archive, error = zip_packer.resolve(self.archive_box.get_text(), self._folder, self._name)

        if archive is None:
            warn(self, error or "That is not somewhere a zip file can go.", "Pack files")
            self.archive_box.grab_focus()
            return

        options = self.gather()
        _last = dataclasses.replace(options, move=False, separate=False)
        self.finish(PackRequest(archive, options))


def ask(owner, items: list[FileItem], folder: str, name: str) -> PackRequest | None:
    """None when the dialog was cancelled.

    folder: where the archive is offered, the other pane's folder.
    name: what it is offered as, without the extension."""
    return PackWindow(owner, items, folder, name).run()
