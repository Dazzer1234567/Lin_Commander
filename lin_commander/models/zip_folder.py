"""Shows a zip file as a folder: lists what is in it, a level at a time, and copies it out.

Ported from DAZ Commander's Services/ZipFolder.cs. Reading only: nothing here changes
an archive. No UI: every function may run on a worker thread.

Linux differences from the C#: paths use "/" and compare case-sensitively (only the
".zip" extension itself is matched without regard to case); names are not stripped of
trailing dots and spaces, which was a Windows rule; the DOS code page stand-in for names
that do not say what they are written in is cp437.
"""

from __future__ import annotations

import os
import shutil
import tempfile
import threading
import time
import zipfile
import zlib
from dataclasses import dataclass, field

from .file_item import Attr, FileItem
from .progress import FileOpProgress

_CHUNK = 128 * 1024


def is_zip(path: str) -> bool:
    return os.path.splitext(path)[1].lower() == ".zip"


@dataclass(frozen=True)
class ZipLocation:
    """A place inside a zip file: the file itself, and the folder within it. The top of
    the archive is an empty `inside`."""

    archive: str
    inside: str

    @property
    def path(self) -> str:
        """The path a pane shows for it: the zip file's own, carried on into the archive."""
        return self.archive if not self.inside else self.archive + "/" + self.inside

    @property
    def folder(self) -> str:
        """The folder on disk the zip file sits in, for whatever needs a real one."""
        return os.path.dirname(self.archive) or self.archive


@dataclass(frozen=True)
class ZipCopy:
    """One file to come out of an archive, and where it is going. `entry` is the
    entry's name as read (decoded, before tidying)."""

    entry: str
    to: str
    size: int


@dataclass(frozen=True)
class ZipPlan:
    """Everything a copy out of an archive is going to do, worked out before any of it
    is done so that what would be overwritten can be asked about first."""

    source: ZipLocation
    files: list[ZipCopy] = field(default_factory=list)
    folders: list[str] = field(default_factory=list)
    refused: list[str] = field(default_factory=list)

    @property
    def bytes(self) -> int:
        return sum(f.size for f in self.files)

    def clashes(self) -> list[str]:
        """The files that are already there, and would be replaced."""
        return [f.to for f in self.files if os.path.isfile(f.to)]


@dataclass(frozen=True)
class ZipOutcome:
    copied: int
    skipped: int
    cancelled: bool
    failures: list[str]


def locate(path: str | None) -> ZipLocation | None:
    """Finds the zip file a path goes through, if it goes through one:
    "/a/b.zip/docs" is the folder "docs" in "/a/b.zip". A folder that merely has .zip
    in its name is a folder, and is passed over: only an existing regular file counts.
    """
    if path is None or not path.strip():
        return None

    path = path.strip().rstrip("/")
    lower = path.lower()

    start = 0
    while start < len(path):
        at = lower.find(".zip", start)
        if at < 0:
            return None

        end = at + 4
        start = end

        if end < len(path) and path[end] != "/":  # ".zipped", "a.zip.bak"
            continue

        archive = path[:end]
        try:
            if os.path.isfile(archive):
                return ZipLocation(archive, path[end + 1 :].strip("/") if end < len(path) else "")
        except (OSError, ValueError):
            pass  # an unreadable location is simply not an archive

    return None


# ================= What is in an archive =================


@dataclass(frozen=True)
class _Entry:
    name: str  # as read (decoded), which is what the archive knows the entry by
    path: str  # tidied for use: forward slashes, no empty parts, nothing unsafe
    is_folder: bool
    size: int
    modified: float
    attributes: Attr


@dataclass(frozen=True)
class _Contents:
    archive: str
    written: int
    length: int
    entries: list[_Entry]


# The last archive read. Stepping through the folders of one archive asks for the same
# list over and over, and a large one takes a moment to read.
_last: _Contents | None = None
_gate = threading.Lock()


def _name_of(info: zipfile.ZipInfo) -> str:
    """Reads an entry name. One flagged as UTF-8 is already right. Otherwise zipfile has
    read it as cp437; newer programs write UTF-8 without saying so, and older Windows ones
    the DOS code page. Text that is valid UTF-8 almost never came from anything else, so
    that is tried first and the code page is what is left.
    """
    if info.flag_bits & 0x800:
        return info.filename
    try:
        raw = info.orig_filename.encode("cp437")
    except UnicodeEncodeError:
        return info.filename
    try:
        name = raw.decode("utf-8")
    except UnicodeDecodeError:
        name = info.orig_filename
    # zipfile cuts a name at a NUL; do the same with the re-read one
    nul = name.find("\0")
    return name[:nul] if nul >= 0 else name


def _stamp_of(info: zipfile.ZipInfo) -> float:
    """The entry's date as local-time epoch seconds; 0 when it cannot be read."""
    try:
        return time.mktime(tuple(info.date_time) + (0, 0, -1))
    except (OverflowError, ValueError, OSError, TypeError):
        return 0.0


def _dos_attributes(info: zipfile.ZipInfo) -> Attr:
    """The low byte is the DOS attributes, where the archive came from a DOS or Windows
    program; anything else in there is another system's and not ours."""
    if info.create_system != 0:
        return Attr.NONE
    return Attr(info.external_attr & 0x27)  # READONLY, HIDDEN, SYSTEM, ARCHIVE


def _tidy(name: str) -> str | None:
    """A stored name made safe to use as a path. None for one that must not be used at
    all: a name that climbs out of its folder with ".." would land wherever it liked on
    disk. Trailing dots and spaces are kept: that was a Windows rule, not a Linux one.
    """
    parts = []
    for part in name.replace("\\", "/").split("/"):
        if not part or part == ".":
            continue
        if part == "..":
            return None
        clean = part.replace("\0", "_")
        parts.append(clean or "_")
    return "/".join(parts) if parts else None


def _open(archive: str) -> zipfile.ZipFile:
    return zipfile.ZipFile(archive, "r")


def _read(archive: str) -> _Contents:
    global _last
    st = os.stat(archive)

    with _gate:
        known = _last
        if (
            known is not None
            and known.archive == archive
            and known.written == st.st_mtime_ns
            and known.length == st.st_size
        ):
            return known

    entries = []
    with _open(archive) as zf:
        for info in zf.infolist():
            raw = _name_of(info)
            name = raw.replace("\\", "/")
            path = _tidy(name)
            if path is None:
                continue
            is_folder = name.endswith("/")
            entries.append(
                _Entry(raw, path, is_folder, 0 if is_folder else info.file_size,
                       _stamp_of(info), _dos_attributes(info))
            )

    read = _Contents(archive, st.st_mtime_ns, st.st_size, entries)
    with _gate:
        _last = read
    return read


def _prefix(inside: str) -> str:
    return "" if not inside else inside.replace("\\", "/").strip("/") + "/"


def _under(path: str, prefix: str) -> str | None:
    """What is left of an entry's path if it lies in this folder or below it; None if
    it does not. "" is the folder's own entry."""
    if not prefix:
        return path
    # the folder's own entry, which has lost its closing slash in being tidied
    if len(path) == len(prefix) - 1 and prefix.startswith(path):
        return ""
    if not path.startswith(prefix):
        return None
    return path[len(prefix) :]


_HIDDEN = Attr.HIDDEN | Attr.SYSTEM


def list_folder(where: ZipLocation, show_hidden: bool) -> list[FileItem]:
    """One level of the archive, as rows for a pane. A folder is listed whether the
    archive has an entry for it or only for the files inside it - most archives leave
    them out. Raises FileNotFoundError for a folder that is not in the archive, and
    zipfile.BadZipFile (or OSError) for a file that cannot be read as one.
    """
    items: list[FileItem] = []

    parent = os.path.dirname(where.path)
    if parent:
        items.append(FileItem.parent(parent))

    prefix = _prefix(where.inside)
    folders: dict[str, tuple[float, Attr]] = {}
    found = False

    for entry in _read(where.archive).entries:
        rest = _under(entry.path, prefix)
        if rest is None:
            continue
        found = True
        if not rest:
            continue  # the entry for this very folder

        slash = rest.find("/")

        if slash >= 0 or entry.is_folder:
            name = rest[:slash] if slash >= 0 else rest
            own = slash < 0  # the folder's own entry, not something inside it
            seen = folders.get(name, (0.0, Attr.NONE))
            folders[name] = (
                entry.modified if own or entry.modified > seen[0] else seen[0],
                entry.attributes if own else seen[1],
            )
            continue

        attributes = entry.attributes
        if rest.startswith("."):
            attributes |= Attr.HIDDEN
        if not show_hidden and attributes & _HIDDEN:
            continue

        items.append(
            FileItem(
                full_path=where.path + "/" + rest,
                file_name=rest,
                size=entry.size,
                modified=entry.modified,
                attributes=attributes,
            )
        )

    if not found and where.inside:
        raise FileNotFoundError(
            f'There is no folder "{where.inside}" in {os.path.basename(where.archive)}.'
        )

    for name, (modified, attributes) in folders.items():
        if name.startswith("."):
            attributes |= Attr.HIDDEN
        if not show_hidden and attributes & _HIDDEN:
            continue
        items.append(
            FileItem(
                full_path=where.path + "/" + name,
                file_name=name,
                is_directory=True,
                modified=modified,
                attributes=attributes | Attr.DIRECTORY,
            )
        )

    return items


# ================= Copying out =================


def plan(source: ZipLocation, names: list[str], target: str, into_folder: bool = False) -> ZipPlan:
    """Works out where everything would go, without writing anything. The target is read
    the way a copy between two folders reads it: an existing folder takes the items under
    their own names; one item sent to a path that is not a folder is copied under that
    name; several make the folder on the way.

    into_folder: the target is a folder, made if it is not there, whatever is being
    copied: never a new name for the one item. Unpacking is always into a folder.
    """
    target = target.strip()
    target = target.rstrip("/") or ("/" if target.startswith("/") else target)

    rename = not into_folder and len(names) == 1 and not os.path.isdir(target)
    wanted = set(names)

    files: list[ZipCopy] = []
    folders: list[str] = []
    refused: list[str] = []
    prefix = _prefix(source.inside)
    bound = (os.path.dirname(target) or target) if rename else target

    for entry in _read(source.archive).entries:
        rest = _under(entry.path, prefix)
        if not rest:
            continue

        slash = rest.find("/")
        top = rest if slash < 0 else rest[:slash]
        if top not in wanted:
            continue

        below = "" if slash < 0 else rest[slash + 1 :]
        root = target if rename else os.path.join(target, top)
        to = os.path.join(root, below) if below else root

        # Belt and braces: the names were tidied when the archive was read, and this is
        # the check that what comes of them is still inside the place being copied to.
        if not _inside(to, bound):
            refused.append(entry.name)
            continue

        if entry.is_folder:
            folders.append(to)
        else:
            files.append(ZipCopy(entry.name, to, entry.size))

    return ZipPlan(source, files, folders, refused)


def _inside(path: str, folder: str) -> bool:
    try:
        full = os.path.abspath(path)
        root = os.path.abspath(folder).rstrip("/") + "/"
        return full.startswith(root)
    except (OSError, ValueError):
        return False


_UNREADABLE = "it is encrypted, damaged, or packed in a way this cannot read"


def _reason(ex: BaseException) -> str:
    if isinstance(ex, (zipfile.BadZipFile, zlib.error, EOFError, NotImplementedError)):
        return _UNREADABLE
    # zipfile says "File x is encrypted, password required" / "Bad password for file"
    if isinstance(ex, RuntimeError) and ("encrypted" in str(ex) or "password" in str(ex)):
        return _UNREADABLE
    if isinstance(ex, OSError) and ex.strerror:
        return ex.strerror
    return str(ex) or type(ex).__name__


def extract(plan: ZipPlan, overwrite: bool, progress: FileOpProgress | None = None) -> ZipOutcome:
    """Carries out a plan. A file that cannot be copied is noted and the rest go on: one
    bad entry should not cost the others. overwrite=False leaves alone whatever is
    already there.
    """
    failures = [f"{name}: not a safe path" for name in plan.refused]
    copied = skipped = 0
    cancelled = False

    if progress:
        progress.started()

    try:
        with _open(plan.source.archive) as zf:
            by_name: dict[str, zipfile.ZipInfo] = {}
            for info in zf.infolist():
                by_name.setdefault(_name_of(info), info)

            for folder in plan.folders:
                try:
                    os.makedirs(folder, exist_ok=True)
                except OSError as ex:
                    failures.append(f"{os.path.basename(folder)}: {_reason(ex)}")

            total = max(1, plan.bytes)
            done = 0

            for file in plan.files:
                if progress and progress.cancel_requested:
                    cancelled = True
                    break

                name = os.path.basename(file.to)
                if progress:
                    progress.item_started(name)

                if not overwrite and os.path.isfile(file.to):
                    skipped += 1
                    done += file.size
                    if progress:
                        progress.advanced(done / total)
                        progress.item_finished()
                    continue

                try:
                    info = by_name.get(file.entry)
                    if info is None:
                        raise LookupError("It is no longer in the archive.")

                    os.makedirs(os.path.dirname(file.to), exist_ok=True)

                    opened = finished = False
                    try:
                        with zf.open(info) as src:
                            with open(file.to, "wb") as dst:
                                opened = True
                                written = 0
                                while chunk := src.read(_CHUNK):
                                    dst.write(chunk)
                                    written += len(chunk)
                                    if progress:
                                        progress.advanced((done + written) / total)
                                        # A large file is given up part way, not seen through.
                                        if progress.cancel_requested:
                                            cancelled = True
                                            break
                                finished = not cancelled

                        if finished:
                            stamp = _stamp_of(info)
                            if stamp > 0:
                                try:
                                    os.utime(file.to, (stamp, stamp))
                                except OSError:
                                    pass  # the file is there; its date is a nicety
                            copied += 1
                    finally:
                        # Half a file is worse than none: it looks like the real thing.
                        # Only what this opened is removed, never a file it could not open.
                        if opened and not finished:
                            try:
                                os.remove(file.to)
                            except OSError:
                                pass
                except Exception as ex:
                    failures.append(f"{name}: {_reason(ex)}")

                done += file.size
                if progress:
                    progress.advanced(done / total)
                    progress.item_finished()

                if cancelled:
                    break
    except Exception as ex:
        failures.append(f"{os.path.basename(plan.source.archive)}: {_reason(ex)}")
    finally:
        if progress:
            progress.finished()

    return ZipOutcome(copied, skipped, cancelled, failures)


# ================= Opening a single file =================


def _temp_root() -> str:
    return os.path.join(tempfile.gettempdir(), "lin-commander", "zip")


def _stable_hash(text: str) -> int:
    """Python's hash() of a str differs from run to run, which would make a new folder
    every time. 31*h + c with int32 wraparound, as the C# did."""
    h = 23
    for c in text:
        h = (h * 31 + ord(c)) & 0xFFFFFFFF
    return h - 0x100000000 if h >= 0x80000000 else h


def extract_to_temp(source: ZipLocation, name: str) -> str:
    """Copies one file out to a temporary folder and says where it went, for viewing it
    or handing it to the program that opens it. Each archive gets a folder of its own, so
    two files of one name from two archives do not land on each other.
    """
    st = os.stat(source.archive)
    key = f"{source.archive}|{st.st_mtime_ns}|{source.inside}"
    stem = os.path.splitext(os.path.basename(source.archive))[0]
    folder = os.path.join(_temp_root(), f"{stem}-{_stable_hash(key) & 0xFFFFFFFF:08x}")

    p = plan(source, [name], os.path.join(folder, name))
    if not p.files:
        raise FileNotFoundError(f'"{name}" is not a file in the archive.')

    # Already out from an earlier look, and the archive has not changed since or the
    # folder would be another one. Copying it again would fail if it is still open.
    copy = p.files[0]
    try:
        if os.path.isfile(copy.to) and os.path.getsize(copy.to) == copy.size:
            return copy.to
    except OSError:
        pass

    outcome = extract(p, overwrite=True)
    if outcome.failures:
        raise OSError(outcome.failures[0])
    return copy.to


def clear_old_temp() -> None:
    """Clears out temporary copies from earlier, at start-up. Only what is more than a day
    old: a document opened from an archive may still be open in its program, or in
    another copy of this one."""
    root = _temp_root()
    try:
        if not os.path.isdir(root):
            return
        cutoff = time.time() - 86400
        for entry in os.scandir(root):
            try:
                if entry.is_dir(follow_symlinks=False) and entry.stat(follow_symlinks=False).st_mtime < cutoff:
                    shutil.rmtree(entry.path)
            except OSError:
                pass  # still in use; it will go another time
    except OSError:
        pass  # tidying up is never worth failing over
