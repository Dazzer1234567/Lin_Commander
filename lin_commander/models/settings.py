"""Everything remembered between runs, and the workspace/shortcut model.

Ported from DAZ Commander's Services/AppSettings.cs, Models/Workspace.cs and
Models/CenterItem.cs. Kept free of GTK so it can be tested headlessly.
"""

from __future__ import annotations

import json
import os
import shutil
import sys
from dataclasses import dataclass, field

from gi.repository import GLib

# ================= Shortcuts =================

USUAL_ICON_SIZE = 30.0
SMALLEST_ICON_SIZE = 12.0

# Things whose own icon identifies them well enough to stand alone on a button.
# A .desktop launcher and an AppImage are the Linux counterparts of .exe and .lnk.
_APPLICATION_EXTENSIONS = {".desktop", ".appimage"}

# Things that can be handed a file on the command line. Narrower than "not a
# folder": dropping a file on a shortcut to a document should do nothing.
_LAUNCHABLE_EXTENSIONS = {".desktop", ".appimage", ".sh"}


def _extension(path: str) -> str:
    return os.path.splitext(path)[1].lower()


def _is_executable_file(path: str) -> bool:
    try:
        return os.path.isfile(path) and os.access(path, os.X_OK)
    except OSError:
        return False


@dataclass
class Shortcut:
    """One button on a toolbar, or how a centre-strip button looks."""

    label: str = ""
    target: str = ""
    arguments: str | None = None
    row: int = 0
    show_label: bool = True
    icon_source: str | None = None
    icon_size: float | None = None

    def icon_size_within(self, largest: float) -> float:
        """The size to draw at, kept to what the button has room for."""
        size = USUAL_ICON_SIZE if self.icon_size is None else self.icon_size
        return min(max(size, SMALLEST_ICON_SIZE), max(SMALLEST_ICON_SIZE, largest))

    @staticmethod
    def is_application(path: str) -> bool:
        return _extension(path) in _APPLICATION_EXTENSIONS or (
            _extension(path) == "" and _is_executable_file(path)
        )

    @staticmethod
    def accepts_files(path: str) -> bool:
        return _extension(path) in _LAUNCHABLE_EXTENSIONS or (
            _extension(path) == "" and _is_executable_file(path)
        )

    def argv_for(self, paths: list[str]) -> list[str]:
        """The arguments for handing these files to this shortcut's program.
        Each path is its own argument, which is the Linux form of the quoting
        the Windows version had to do."""
        extra = GLib.shell_parse_argv(self.arguments)[1] if (self.arguments or "").strip() else []
        return extra + list(paths)

    # --- JSON --------------------------------------------------------------

    def to_json(self) -> dict:
        return {
            "label": self.label,
            "target": self.target,
            "arguments": self.arguments,
            "row": self.row,
            "show_label": self.show_label,
            "icon_source": self.icon_source,
            "icon_size": self.icon_size,
        }

    @staticmethod
    def from_json(data) -> "Shortcut":
        if not isinstance(data, dict):
            return Shortcut()
        size = data.get("icon_size")
        return Shortcut(
            label=str(data.get("label") or ""),
            target=str(data.get("target") or ""),
            arguments=data.get("arguments") if isinstance(data.get("arguments"), str) else None,
            row=_int(data.get("row"), 0),
            show_label=bool(data.get("show_label", True)),
            icon_source=data.get("icon_source") if isinstance(data.get("icon_source"), str) else None,
            icon_size=float(size) if isinstance(size, (int, float)) else None,
        )


# ================= Pane layouts =================

LAYOUT_DEFAULT_WIDTH = 170.0
LAYOUT_MIN_WIDTH = 70.0
LAYOUT_MAX_WIDTH = 600.0


def _leaf(path: str) -> str:
    trimmed = path.rstrip("/")
    name = os.path.basename(trimmed)
    return name if name else (trimmed or "/")


@dataclass
class PaneLayout:
    """A remembered pair of folders, one per pane, restored by one button."""

    name: str = ""
    left_path: str = ""
    right_path: str = ""
    width: float = LAYOUT_DEFAULT_WIDTH

    @property
    def summary(self) -> str:
        return f"{_leaf(self.left_path)}  |  {_leaf(self.right_path)}"

    def to_json(self) -> dict:
        return {
            "name": self.name,
            "left_path": self.left_path,
            "right_path": self.right_path,
            "width": self.width,
        }

    @staticmethod
    def from_json(data) -> "PaneLayout":
        if not isinstance(data, dict):
            return PaneLayout()
        width = data.get("width")
        return PaneLayout(
            name=str(data.get("name") or ""),
            left_path=str(data.get("left_path") or ""),
            right_path=str(data.get("right_path") or ""),
            width=float(width) if isinstance(width, (int, float)) else LAYOUT_DEFAULT_WIDTH,
        )


# ================= Workspaces =================


@dataclass
class Workspace:
    """A named set of shortcut buttons and saved layouts. Only one is shown."""

    name: str = ""
    buttons: list[Shortcut] = field(default_factory=list)
    shortcut_rows: int = 1
    layouts: list[PaneLayout] = field(default_factory=list)

    def buttons_on_row(self, row: int) -> list[Shortcut]:
        top = max(0, self.shortcut_rows - 1)
        return [b for b in self.buttons if min(max(b.row, 0), top) == row]

    def __str__(self) -> str:
        return self.name

    def to_json(self) -> dict:
        return {
            "name": self.name,
            "buttons": [b.to_json() for b in self.buttons],
            "shortcut_rows": self.shortcut_rows,
            "layouts": [l.to_json() for l in self.layouts],
        }

    @staticmethod
    def from_json(data) -> "Workspace":
        if not isinstance(data, dict):
            return Workspace()
        return Workspace(
            name=str(data.get("name") or ""),
            buttons=[Shortcut.from_json(b) for b in _list(data.get("buttons"))],
            shortcut_rows=max(1, _int(data.get("shortcut_rows"), 1)),
            layouts=[PaneLayout.from_json(l) for l in _list(data.get("layouts"))],
        )


# ================= The centre strip =================

VOLUME = "volume"
MATCH = "match"
QUICK_FOLDER = "quickFolder"
SCRATCHPAD = "scratchpad"
COPY_NAME = "copyName"
COPY_PATH = "copyPath"
SEARCH = "search"

BUILT_INS = [VOLUME, MATCH, QUICK_FOLDER, SCRATCHPAD, COPY_NAME, COPY_PATH, SEARCH]

DEFAULT_LABELS = {
    VOLUME: "V drive",
    MATCH: "Match panes",
    QUICK_FOLDER: "Quick folder",
    SCRATCHPAD: "Scratchpad",
    COPY_NAME: "Copy name",
    COPY_PATH: "Copy full path",
    SEARCH: "Find files",
}


@dataclass
class CenterItem:
    """One button on the centre strip: a built-in command, or a folder or
    program dropped there. Both carry a Shortcut, which is what the properties
    dialog edits; for a built-in it only holds how the button looks."""

    command: str = ""
    shortcut: Shortcut | None = None

    @property
    def is_built_in(self) -> bool:
        return len(self.command) > 0

    @property
    def look(self) -> Shortcut:
        if self.shortcut is None:
            self.shortcut = Shortcut(label=DEFAULT_LABELS.get(self.command, ""), show_label=False)
        return self.shortcut

    @staticmethod
    def for_command(command: str) -> "CenterItem":
        return CenterItem(command=command)

    @staticmethod
    def for_shortcut(shortcut: Shortcut) -> "CenterItem":
        return CenterItem(shortcut=shortcut)

    def to_json(self) -> dict:
        return {
            "command": self.command,
            "shortcut": self.shortcut.to_json() if self.shortcut else None,
        }

    @staticmethod
    def from_json(data) -> "CenterItem":
        if not isinstance(data, dict):
            return CenterItem()
        shortcut = data.get("shortcut")
        return CenterItem(
            command=str(data.get("command") or ""),
            shortcut=Shortcut.from_json(shortcut) if isinstance(shortcut, dict) else None,
        )


# ================= The settings file =================

THEME_DARK = "dark"
THEME_LIGHT = "light"

SCALE_LADDER = [0.75, 1.0, 1.25, 1.5, 1.75, 2.0]

FILE_NAME = "settings.json"


def nearest_scale(scale: float) -> float:
    """The rung nearest a value, for one that came from an older settings file."""
    return min(SCALE_LADDER, key=lambda rung: abs(rung - scale))


def default_quick_folder() -> str:
    path = GLib.get_user_special_dir(GLib.UserDirectory.DIRECTORY_DOWNLOAD)
    return path or os.path.join(GLib.get_home_dir(), "Downloads")


def app_directory() -> str:
    """Where the program itself lives: the repository the launcher runs from."""
    return os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def resolve(app_dir: str, per_user_dir: str) -> str:
    """Portable when a settings file already sits beside the program, per-user
    otherwise. Driven by the file being there, not by whether the folder is
    writable, so going portable is a deliberate act."""
    beside = os.path.join(app_dir, FILE_NAME)
    try:
        if os.path.isfile(beside):
            return beside
    except OSError:
        pass
    return os.path.join(per_user_dir, FILE_NAME)


def default_file_path() -> str:
    return resolve(app_directory(), os.path.join(GLib.get_user_config_dir(), "lin-commander"))


@dataclass
class AppSettings:
    left_path: str = ""
    right_path: str = ""
    window_width: float = 1280
    window_height: float = 760
    maximized: bool = False
    split_ratio: float = 0.5
    show_hidden: bool = False
    ui_scale: float = 1.0
    theme: str = THEME_DARK
    # Empty means "find one": see shell.editor_command.
    editor: str = ""
    terminal: str = ""
    workspaces: list[Workspace] = field(default_factory=list)
    active_workspace: str = ""
    quick_folder: str = ""
    # Where the centre strip's V button goes. Windows had a V: drive; on Linux
    # it is whatever folder is chosen for it (Ctrl+click the button).
    volume_folder: str = ""
    center_bar: list[CenterItem] = field(default_factory=list)
    seeded_center_commands: list[str] = field(default_factory=list)

    file_path: str = field(default="", repr=False, compare=False)

    # --- loading ------------------------------------------------------------

    @staticmethod
    def load(path: str | None = None) -> "AppSettings":
        path = path or default_file_path()
        try:
            if os.path.isfile(path):
                with open(path, encoding="utf-8") as handle:
                    data = json.load(handle)
                if isinstance(data, dict):
                    loaded = AppSettings.from_json(data)
                    loaded.file_path = path
                    return loaded.with_defaults()
        except (OSError, ValueError, TypeError, AttributeError):
            # Corrupt settings must never block startup, but the next save
            # would overwrite them: keep a copy so a bad edit is recoverable.
            _quarantine(path)

        fresh = AppSettings()
        fresh.file_path = path
        return fresh.with_defaults()

    @staticmethod
    def from_json(data: dict) -> "AppSettings":
        theme = data.get("theme")
        theme = theme.lower() if isinstance(theme, str) else THEME_DARK
        if theme not in (THEME_DARK, THEME_LIGHT):
            theme = THEME_DARK  # one unknown word must not cost the workspaces

        return AppSettings(
            left_path=_str(data.get("left_path")),
            right_path=_str(data.get("right_path")),
            window_width=_float(data.get("window_width"), 1280),
            window_height=_float(data.get("window_height"), 760),
            maximized=bool(data.get("maximized", False)),
            split_ratio=_float(data.get("split_ratio"), 0.5),
            show_hidden=bool(data.get("show_hidden", False)),
            ui_scale=_float(data.get("ui_scale"), 1.0),
            theme=theme,
            editor=_str(data.get("editor")),
            terminal=_str(data.get("terminal")),
            workspaces=[Workspace.from_json(w) for w in _list(data.get("workspaces"))],
            active_workspace=_str(data.get("active_workspace")),
            quick_folder=_str(data.get("quick_folder")),
            volume_folder=_str(data.get("volume_folder")),
            center_bar=[CenterItem.from_json(c) for c in _list(data.get("center_bar"))],
            seeded_center_commands=[
                c for c in _list(data.get("seeded_center_commands")) if isinstance(c, str)
            ],
        )

    def with_defaults(self) -> "AppSettings":
        """Fills in anything an older or hand-edited file may be missing."""
        if not self.workspaces:
            self.workspaces.append(Workspace(name="General"))

        if not any(w.name == self.active_workspace for w in self.workspaces):
            self.active_workspace = self.workspaces[0].name

        # A command this file has never seen is appended, so a new button shows
        # up for older settings, while one that was removed stays removed.
        for command in BUILT_INS:
            if command in self.seeded_center_commands:
                continue
            self.seeded_center_commands.append(command)
            if not any(item.command == command for item in self.center_bar):
                self.center_bar.append(CenterItem.for_command(command))

        if not self.quick_folder.strip():
            self.quick_folder = default_quick_folder()

        self.split_ratio = min(max(self.split_ratio, 0.15), 0.85)
        self.ui_scale = nearest_scale(self.ui_scale)
        return self

    # --- saving -------------------------------------------------------------

    def to_json(self) -> dict:
        return {
            "left_path": self.left_path,
            "right_path": self.right_path,
            "window_width": self.window_width,
            "window_height": self.window_height,
            "maximized": self.maximized,
            "split_ratio": self.split_ratio,
            "show_hidden": self.show_hidden,
            "ui_scale": self.ui_scale,
            "theme": self.theme,
            "editor": self.editor,
            "terminal": self.terminal,
            "workspaces": [w.to_json() for w in self.workspaces],
            "active_workspace": self.active_workspace,
            "quick_folder": self.quick_folder,
            "volume_folder": self.volume_folder,
            "center_bar": [c.to_json() for c in self.center_bar],
            "seeded_center_commands": list(self.seeded_center_commands),
        }

    def save(self) -> None:
        """Best effort, and atomic: a crash mid-write never leaves half a file."""
        path = self.file_path or default_file_path()
        try:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            temporary = path + ".tmp"
            with open(temporary, "w", encoding="utf-8") as handle:
                json.dump(self.to_json(), handle, indent=2)
            os.replace(temporary, path)
        except OSError as error:
            print(f"lin-commander: could not save settings: {error}", file=sys.stderr)


def _quarantine(path: str) -> None:
    try:
        if os.path.isfile(path):
            shutil.copyfile(path, path + ".bad")
    except OSError:
        pass


def _int(value, fallback: int) -> int:
    return int(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else fallback


def _float(value, fallback: float) -> float:
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else fallback


def _str(value) -> str:
    return value if isinstance(value, str) else ""


def _list(value) -> list:
    return value if isinstance(value, list) else []
