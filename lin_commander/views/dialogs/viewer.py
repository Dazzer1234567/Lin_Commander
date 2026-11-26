"""The F3 viewer: a file as text, or as hex when it looks binary.

Ported from DAZ Commander's Dialogs/ViewerWindow. Only the head of a large
file is loaded; this is a viewer, not an editor.
"""

from __future__ import annotations

import os

from gi.repository import Gtk

from ...models.lister import format_bytes
from .. import ui
from .base import Dialog

MAX_BYTES = 8 * 1024 * 1024


def looks_binary(data: bytes) -> bool:
    """A NUL byte in the first few KB is the usual giveaway."""
    return b"\0" in data[:8192]


def hex_dump(data: bytes) -> str:
    """Sixteen bytes a line: offset, the bytes in two groups of eight, and the
    printable ones as characters."""
    lines = []
    for offset in range(0, len(data), 16):
        chunk = data[offset:offset + 16]
        parts = [f"{offset:08X}  "]
        for i in range(16):
            parts.append((f"{chunk[i]:02X}" if i < len(chunk) else "  ") + " ")
            if i == 7:
                parts.append(" ")
        parts.append(" ")
        parts.append("".join(chr(b) if 32 <= b < 127 else "." for b in chunk))
        lines.append("".join(parts) + "\n")
    return "".join(lines)


def as_text(data: bytes) -> str:
    # Bad sequences become U+FFFD, as .NET's non-throwing UTF8Encoding does. A
    # NUL cannot be shown by a GTK text box, so it is replaced the same way.
    return data.decode("utf-8", errors="replace").replace("\0", "�")


class ViewerWindow(Dialog):
    def __init__(self, owner, path: str, data: bytes, full_length: int):
        super().__init__(owner, f"View — {os.path.basename(path)}", width=1000, height=700,
                         resizable=True)
        self._path = path
        self._bytes = data
        self._full_length = full_length

        root = ui.vbox(0)

        buttons = ui.hbox(0)
        ui.margins(buttons, 6, 6, 6, 6)
        for index, (text, width, action) in enumerate((
            ("Text", 80, self.show_text),
            ("Hex", 80, self.show_hex),
            ("Wrap", 80, self.toggle_wrap),
            ("Close (Esc)", 110, self.close),
        )):
            button = ui.button(text, width=width, focusable=True, on_click=action)
            if index:
                ui.margins(button, 6, 0, 0, 0)
            buttons.append(button)
        root.append(buttons)

        self.body = Gtk.TextView()
        self.body.add_css_class("lc-text")
        self.body.add_css_class("lc-mono")
        self.body.set_editable(False)
        self.body.set_monospace(True)
        self.body.set_wrap_mode(Gtk.WrapMode.NONE)
        scroller = ui.scrolled(self.body, horizontal=True)
        ui.margins(scroller, 6, 0, 6, 0)
        root.append(scroller)

        info_bar = Gtk.Box()
        info_bar.add_css_class("lc-header-bg")
        ui.margins(info_bar, 0, 6, 0, 0)
        self.info = ui.label("", css=("lc-dim",), ellipsize=True, selectable=False)
        self.info.set_hexpand(True)
        ui.margins(self.info, 6, 3, 6, 3)
        info_bar.append(self.info)
        root.append(info_bar)

        self.set_child(root)
        self.connect("map", lambda *_: self.body.grab_focus())

        if looks_binary(data):
            self.show_hex()
        else:
            self.show_text()

    def show_text(self):
        self.body.get_buffer().set_text(as_text(self._bytes))
        self.body.set_wrap_mode(Gtk.WrapMode.NONE)
        self._set_info("text")

    def show_hex(self):
        self.body.get_buffer().set_text(hex_dump(self._bytes))
        self.body.set_wrap_mode(Gtk.WrapMode.NONE)
        self._set_info("hex")

    def toggle_wrap(self):
        self.body.set_wrap_mode(Gtk.WrapMode.NONE if self.body.get_wrap_mode() != Gtk.WrapMode.NONE
                                else Gtk.WrapMode.WORD_CHAR)

    def _set_info(self, mode: str):
        truncated = (f"  (showing first {format_bytes(MAX_BYTES)})"
                     if self._full_length > MAX_BYTES else "")
        self.info.set_text(f"{self._path}  —  {format_bytes(self._full_length)}  —  {mode}{truncated}")


def read_head(path: str) -> tuple[bytes, int]:
    """The first 8 MiB of a file, and its whole length. Raises OSError."""
    with open(path, "rb") as stream:
        full_length = os.fstat(stream.fileno()).st_size
        # a size of 0 may be a file the kernel makes up as it is read (/proc)
        data = stream.read(min(full_length, MAX_BYTES)) if full_length else stream.read(MAX_BYTES)
    return data, max(full_length, len(data))


def show(owner, path: str) -> None:
    """Shows a file modally. Raises OSError when it cannot be read; the caller
    says so."""
    data, full_length = read_head(path)
    ViewerWindow(owner, path, data, full_length).run()
