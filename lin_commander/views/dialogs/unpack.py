"""Unpack files, after Total Commander's: where to, which files, and its boxes
for path names, overwriting, and a folder for each archive.

Ported from DAZ Commander's Dialogs/UnpackWindow.
"""

from __future__ import annotations

import dataclasses
import os
from dataclasses import dataclass

from gi.repository import GLib, Gtk

from ...models import zip_unpacker
from ...models.zip_unpacker import UnpackOptions
from .. import ui
from .base import Dialog, warn
from .pickers import choose_folder


@dataclass
class UnpackRequest:
    """What the dialog was closed with: the folder to unpack into, and how."""

    folder: str
    options: UnpackOptions


# The dialog reopens with the boxes as they were left. Not Overwrite: that
# replaces files without asking, and has to be asked for each time.
_last = UnpackOptions()


def _with_slash(folder: str) -> str:
    return folder.rstrip("/") + "/"


class UnpackWindow(Dialog):
    def __init__(self, owner, prompt: str, folder: str):
        super().__init__(owner, "Unpack files", width=680)
        self._folder = folder

        box = ui.vbox(0)
        ui.margins(box, 16, 16, 16, 16)

        prompt_label = ui.label(prompt, wrap=True)
        prompt_label.set_max_width_chars(1)  # wrap to the window's width, not widen it
        ui.margins(prompt_label, 0, 0, 0, 8)
        box.append(prompt_label)

        self.target_box = ui.entry(_with_slash(folder), mono=True, padded=True)
        self.target_box.set_hexpand(True)
        browse = ui.button("Browse...", width=100, focusable=True,
                           tooltip="Choose the folder to unpack into", on_click=self._browse)
        ui.margins(browse, 8, 0, 0, 0)
        box.append(ui.hbox(0, self.target_box, browse))

        # The boxes are Total Commander's, in its order and its words.
        mask_label = ui.label("Unpack specific files:", css=("lc-dim",))
        mask_label.set_valign(Gtk.Align.CENTER)
        ui.margins(mask_label, 0, 0, 10, 0)
        self.mask_box = ui.entry(_last.mask, mono=True, padded=True)
        self.mask_box.set_hexpand(True)
        self.mask_box.set_tooltip_text("*.txt;*.md takes out either. | leaves out: *.* | *.bak")
        mask_row = ui.hbox(0, mask_label, self.mask_box)
        ui.margins(mask_row, 0, 16, 0, 0)
        box.append(mask_row)

        self.paths_box = ui.check("Unpack path names if stored with files", _last.keep_paths)
        ui.margins(self.paths_box, 0, 16, 0, 0)
        box.append(self.paths_box)
        self.overwrite_box = ui.check("Overwrite existing files")
        ui.margins(self.overwrite_box, 0, 9, 0, 0)
        box.append(self.overwrite_box)
        self.own_folder_box = ui.check(
            "Unpack each archive to a separate subdir (name of the archive)", _last.own_folder)
        ui.margins(self.own_folder_box, 0, 9, 0, 0)
        box.append(self.own_folder_box)

        ok = ui.button("OK", width=100, focusable=True, on_click=self._ok)
        cancel = ui.button("Cancel", width=100, focusable=True, on_click=lambda: self.finish(None))
        self.set_default_button(ok)
        row = self.buttons_row(ok, cancel)
        ui.margins(row, 0, 20, 0, 0)
        box.append(row)
        self.set_child(box)

        def focus(*_):
            self.target_box.grab_focus()
            # selecting to the end also brings the end, the part that differs, into view
            GLib.idle_add(lambda: (self.target_box.select_region(0, -1), False)[1])

        self.connect("map", focus)

    def gather(self) -> UnpackOptions:
        mask = self.mask_box.get_text().strip()
        return UnpackOptions(
            # nothing typed means everything, as it does in Find files
            mask=mask if mask else "*.*",
            keep_paths=self.paths_box.get_active(),
            overwrite=self.overwrite_box.get_active(),
            own_folder=self.own_folder_box.get_active(),
        )

    def _browse(self):
        start = zip_unpacker.resolve(self.target_box.get_text(), self._folder)[0] or self._folder
        chosen = choose_folder(self, "Unpack into", start if os.path.isdir(start) else None)
        if chosen is not None:
            self.target_box.set_text(_with_slash(chosen))

    def _ok(self):
        global _last
        folder, error = zip_unpacker.resolve(self.target_box.get_text(), self._folder)

        if folder is None:
            warn(self, error or "That is not somewhere files can be unpacked to.", "Unpack files")
            self.target_box.grab_focus()
            return

        options = self.gather()
        _last = dataclasses.replace(options, overwrite=False)
        self.finish(UnpackRequest(folder, options))


def ask(owner, prompt: str, folder: str) -> UnpackRequest | None:
    """None when the dialog was cancelled. folder: where it is offered, the
    other pane's folder."""
    return UnpackWindow(owner, prompt, folder).run()
