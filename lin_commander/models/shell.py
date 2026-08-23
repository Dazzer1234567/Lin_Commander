"""The three places the Mac version reached into AppKit: revealing a file in the
file manager, opening a terminal, and the clipboard.

Kept in one module so the platform-specific guesswork is in a single place and
`AppState` stays about file commands.
"""

from __future__ import annotations

import os
import shutil

from gi.repository import Gdk, Gio, GLib

# Ordered fallbacks. x-terminal-emulator is Debian's alternatives symlink, so it
# is the right first guess on this system; the rest cover other desktops.
TERMINAL_CANDIDATES = (
    "x-terminal-emulator",
    "lxterminal",
    "gnome-terminal",
    "konsole",
    "xfce4-terminal",
    "alacritty",
    "kitty",
    "foot",
    "xterm",
)


def reveal(paths: list[str], fallback_folder: str) -> str | None:
    """Shows the given files in the desktop's file manager, selected.

    Replaces NSWorkspace.activateFileViewerSelecting (AppState.swift:294-301).
    The freedesktop FileManager1 interface is the only portable way to ask for
    "select this file", and not every desktop registers it — this Raspberry Pi
    does not — so the fallback opens the enclosing folder instead. Returns an
    error message, or None on success.
    """
    uris = [Gio.File.new_for_path(p).get_uri() for p in paths if p]
    if uris:
        try:
            bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
            bus.call_sync(
                "org.freedesktop.FileManager1",
                "/org/freedesktop/FileManager1",
                "org.freedesktop.FileManager1",
                "ShowItems",
                GLib.Variant("(ass)", (uris, "")),
                None,
                Gio.DBusCallFlags.NONE,
                3000,
                None,
            )
            return None
        except GLib.Error:
            # No file manager claims the interface here; open the folder instead.
            pass

    return open_folder(fallback_folder)


def open_folder(folder: str) -> str | None:
    try:
        Gio.AppInfo.launch_default_for_uri(
            Gio.File.new_for_path(folder).get_uri(), None
        )
        return None
    except GLib.Error as error:
        return f"Could not open {os.path.basename(folder) or folder}: {error.message}"


def open_terminal(folder: str, configured: str | None = None) -> str | None:
    """Opens a terminal with its working directory set to `folder`.

    Setting the child's cwd means no per-terminal --working-directory flag is
    needed, which is what makes one code path cover every emulator.
    """
    candidates = [configured] if configured else list(TERMINAL_CANDIDATES)
    for candidate in candidates:
        if not candidate:
            continue
        # A configured value may be a full command line ("foot --some-flag").
        argv = GLib.shell_parse_argv(candidate)[1] if " " in candidate else [candidate]
        if shutil.which(argv[0]) is None:
            continue
        try:
            launcher = Gio.SubprocessLauncher.new(Gio.SubprocessFlags.NONE)
            launcher.set_cwd(folder)
            launcher.spawnv(argv)
            return None
        except GLib.Error as error:
            return f"Could not open a terminal: {error.message}"

    return (
        "No terminal was found. Install one, or set \"terminal\" in "
        "~/.config/lin-commander/settings.json."
    )


def set_clipboard(text: str) -> None:
    """Replaces NSPasteboard.general (AppState.swift:409-412)."""
    display = Gdk.Display.get_default()
    if display is not None:
        display.get_clipboard().set(text)


def read_clipboard(callback) -> None:
    """Reads text from the clipboard, calling back with it (or None).

    Used by the pane's "Paste Path from Clipboard" context-menu item
    (PaneView.swift:302-310).
    """
    display = Gdk.Display.get_default()
    if display is None:
        callback(None)
        return

    def done(clipboard, result):
        try:
            callback(clipboard.read_text_finish(result))
        except GLib.Error:
            callback(None)

    display.get_clipboard().read_text_async(None, done)
