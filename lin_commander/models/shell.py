"""Starting other programs: opening files, the editor, a terminal, the file
manager, the property sheet, shortcuts and the command line.

The Windows version leaned on ShellExecute for all of these. On Linux each one
is a small decision, so they live here in one place.
"""

from __future__ import annotations

import os
import shlex
import shutil

from gi.repository import Gio, GLib

TERMINAL_CANDIDATES = (
    "x-terminal-emulator",
    "ptyxis",
    "kgx",
    "gnome-terminal",
    "konsole",
    "xfce4-terminal",
    "lxterminal",
    "mate-terminal",
    "tilix",
    "alacritty",
    "kitty",
    "foot",
    "xterm",
)

EDITOR_CANDIDATES = (
    "gnome-text-editor",
    "gedit",
    "kate",
    "kwrite",
    "mousepad",
    "xed",
    "pluma",
    "featherpad",
    "geany",
)


class LaunchError(Exception):
    pass


def _spawn(argv: list[str], cwd: str | None) -> None:
    try:
        launcher = Gio.SubprocessLauncher.new(Gio.SubprocessFlags.NONE)
        if cwd and os.path.isdir(cwd):
            launcher.set_cwd(cwd)
        launcher.spawnv(argv)
    except GLib.Error as error:
        raise LaunchError(error.message) from None


def open_default(path: str) -> None:
    """Opens a file in whatever program the desktop uses for its kind."""
    try:
        Gio.AppInfo.launch_default_for_uri(Gio.File.new_for_path(path).get_uri(), None)
    except GLib.Error as error:
        raise LaunchError(error.message) from None


def _desktop_app(path: str):
    try:
        return Gio.DesktopAppInfo.new_from_filename(path)
    except (TypeError, GLib.Error):
        return None


def run(target: str, arguments: str | None, cwd: str) -> None:
    """A shortcut's program, or a document opened in its own program: the
    counterpart of ShellExecute with UseShellExecute."""
    if target.lower().endswith(".desktop"):
        app = _desktop_app(target)
        if app is None:
            raise LaunchError(f"{os.path.basename(target)} is not a launcher that can be started.")
        try:
            app.launch([], None)
        except GLib.Error as error:
            raise LaunchError(error.message) from None
        return

    if os.path.isfile(target) and os.access(target, os.X_OK):
        extra = GLib.shell_parse_argv(arguments)[1] if (arguments or "").strip() else []
        _spawn([target] + extra, cwd)
        return

    open_default(target)


def open_with(target: str, argv_files: list[str], cwd: str) -> None:
    """Hands files to a program, as dropping them onto it would."""
    if target.lower().endswith(".desktop"):
        app = _desktop_app(target)
        if app is None:
            raise LaunchError(f"{os.path.basename(target)} is not a launcher that can be started.")
        files = [Gio.File.new_for_path(p) for p in argv_files if not p.startswith("-")]
        try:
            app.launch(files, None)
        except GLib.Error as error:
            raise LaunchError(error.message) from None
        return
    _spawn([target] + argv_files, cwd)


def editor_command(configured: str) -> list[str]:
    if configured.strip():
        return GLib.shell_parse_argv(configured)[1]
    for candidate in EDITOR_CANDIDATES:
        if shutil.which(candidate):
            return [candidate]
    return []


def edit(path: str, configured: str) -> None:
    command = editor_command(configured)
    if not command:
        # No known editor: the desktop's choice for text files will do.
        app = Gio.AppInfo.get_default_for_type("text/plain", False)
        if app is None:
            raise LaunchError('No text editor was found. Set "editor" in settings.json.')
        try:
            app.launch([Gio.File.new_for_path(path)], None)
        except GLib.Error as error:
            raise LaunchError(error.message) from None
        return
    _spawn(command + [path], os.path.dirname(path))


def _terminal_argv(configured: str) -> list[str] | None:
    candidates = [configured] if configured.strip() else list(TERMINAL_CANDIDATES)
    env = os.environ.get("TERMINAL")
    if env and not configured.strip():
        candidates.insert(0, env)
    for candidate in candidates:
        argv = GLib.shell_parse_argv(candidate)[1] if " " in candidate else [candidate]
        if argv and shutil.which(argv[0]):
            return argv
    return None


def open_terminal(folder: str, configured: str = "") -> None:
    """Opens a terminal whose working directory is the folder. Setting the
    child's cwd means one code path covers every emulator."""
    argv = _terminal_argv(configured)
    if argv is None:
        raise LaunchError('No terminal was found. Set "terminal" in settings.json.')
    _spawn(argv, folder)


def run_in_terminal(command: str, folder: str, configured: str = "") -> None:
    """The counterpart of "cmd /k": the command runs in a terminal that stays
    open afterwards."""
    argv = _terminal_argv(configured)
    if argv is None:
        raise LaunchError('No terminal was found. Set "terminal" in settings.json.')
    shell = os.environ.get("SHELL") or "/bin/sh"
    keep_open = f"{command}; exec {shlex.quote(shell)}"
    name = os.path.basename(argv[0])
    if name in ("gnome-terminal", "ptyxis", "kgx", "tilix"):
        argv = argv + ["--", shell, "-c", keep_open]
    else:
        argv = argv + ["-e", shell, "-c", keep_open]
    _spawn(argv, folder)


def _file_manager_call(method: str, uris: list[str]) -> bool:
    try:
        bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        bus.call_sync(
            "org.freedesktop.FileManager1",
            "/org/freedesktop/FileManager1",
            "org.freedesktop.FileManager1",
            method,
            GLib.Variant("(ass)", (uris, "")),
            None,
            Gio.DBusCallFlags.NONE,
            3000,
            None,
        )
        return True
    except GLib.Error:
        return False


def open_file_manager(folder: str) -> None:
    """The counterpart of opening the folder in Explorer."""
    uri = Gio.File.new_for_path(folder).get_uri()
    if _file_manager_call("ShowFolders", [uri]):
        return
    open_default(folder)


def show_properties(path: str) -> None:
    """The file manager's property sheet, by way of the freedesktop
    FileManager1 interface. Not every desktop provides it."""
    uri = Gio.File.new_for_path(path).get_uri()
    if not _file_manager_call("ShowItemProperties", [uri]):
        raise LaunchError("This desktop's file manager does not offer a properties window.")


def split_command(command: str) -> tuple[str, str]:
    """The program and the rest, the way the Windows command line split them:
    a quoted first word, or everything up to the first space."""
    if command.startswith('"'):
        end = command.find('"', 1)
        if end > 0:
            return command[1:end], command[end + 1 :].strip()
    space = command.find(" ")
    return (command, "") if space < 0 else (command[:space], command[space + 1 :])


def run_command_line(command: str, folder: str, terminal: str = "") -> None:
    """Something typed into the command line. A program that can be found is
    started directly; a file is opened in its program; anything else - a shell
    builtin, a pipeline - runs in a terminal that stays open, as "cmd /k" did."""
    program, rest = split_command(command)
    found = shutil.which(program) if "/" not in program else (
        program if os.access(os.path.join(folder, program) if not os.path.isabs(program) else program, os.X_OK) else None
    )
    shell_syntax = any(ch in command for ch in "|&;<>$`*?")

    if found and not shell_syntax:
        try:
            argv = [found] + (shlex.split(rest) if rest else [])
        except ValueError:
            argv = None
        if argv is not None:
            if "/" in program and not os.path.isabs(program):
                argv[0] = os.path.join(folder, program)
            _spawn(argv, folder)
            return

    candidate = program if os.path.isabs(program) else os.path.join(folder, program)
    if not rest and not shell_syntax and os.path.exists(candidate):
        open_default(candidate)
        return

    run_in_terminal(command, folder, terminal)
