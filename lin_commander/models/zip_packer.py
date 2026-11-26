"""Makes zip files.

Ported from DAZ Commander's Services/ZipPacker.cs. An archive is written under another
name and given its own only once it is whole, so one that is called off or fails leaves
nothing behind, and one that was there already is left as it was.

Taking the originals away after a move is not done here: the UI trashes them, using
`PackOutcome.done` to know what is safe to take.
"""

from __future__ import annotations

import os
import stat
import time
import zipfile
from dataclasses import dataclass, field
from enum import Enum

from . import zip_folder
from .progress import FileOpProgress

# What an archive is called while it is being written.
_UNFINISHED = ".packing"
_CHUNK = 128 * 1024

# Kinds of archive that are not made here, so that asking for one can be refused by name.
_OTHER_ARCHIVES = (".7z", ".rar", ".tar", ".gz", ".tgz", ".bz2", ".xz", ".zst", ".arj",
                   ".lha", ".lzh", ".ace", ".cab", ".uc2")


class CompressionLevel(Enum):
    OPTIMAL = "optimal"  # deflate, level 6
    FASTEST = "fastest"  # deflate, level 1
    SMALLEST = "smallest"  # deflate, level 9
    STORED = "stored"  # no compression


_METHODS = {
    CompressionLevel.OPTIMAL: (zipfile.ZIP_DEFLATED, 6),
    CompressionLevel.FASTEST: (zipfile.ZIP_DEFLATED, 1),
    CompressionLevel.SMALLEST: (zipfile.ZIP_DEFLATED, 9),
    CompressionLevel.STORED: (zipfile.ZIP_STORED, None),
}


@dataclass(frozen=True)
class PackOptions:
    """What the pack dialog was told, a field to each of its boxes. Use
    dataclasses.replace for a changed copy."""

    # A file from inside a folder keeps the path it had under it. Without this they all
    # land at the top of the archive, whatever folder they came from.
    keep_paths: bool = True
    # Folders go in with everything under them. Without this they are passed over, and
    # only the files that were picked are packed.
    recurse: bool = True
    # The originals are taken away once they are in the archive (by the UI, not here).
    move: bool = False
    # An archive for each thing picked, named after it, in place of one for all.
    separate: bool = False
    level: CompressionLevel = CompressionLevel.OPTIMAL


@dataclass(frozen=True)
class PackFile:
    """One file or empty folder to go into an archive, and what it is called there.
    entry: forward slashes, and a closing one for a folder. top: the thing that was
    picked, which this is or is somewhere under."""

    source: str
    entry: str
    size: int
    top: str


@dataclass(frozen=True)
class PackRefusal:
    """Something that was picked, or lay under it, and is not going in."""

    name: str
    why: str
    top: str


@dataclass(frozen=True)
class PackPlan:
    """Everything one archive is going to hold, worked out before any of it is written
    so that an archive already there can be asked about first."""

    archive: str
    sources: list[str] = field(default_factory=list)
    files: list[PackFile] = field(default_factory=list)
    folders: list[PackFile] = field(default_factory=list)
    refused: list[PackRefusal] = field(default_factory=list)

    @property
    def bytes(self) -> int:
        return sum(f.size for f in self.files)

    @property
    def empty(self) -> bool:
        """Nothing to put in it, so no archive is made."""
        return not self.files and not self.folders

    @property
    def clashes(self) -> bool:
        """There is a file of this name already, and it would be replaced."""
        return os.path.isfile(self.archive)


@dataclass(frozen=True)
class PackOutcome:
    """packed: files that went in. made: the archives written, by path. done: what was
    picked and is now wholly in an archive, with nothing under it left out - what a move
    may take away."""

    packed: int
    cancelled: bool
    made: list[str]
    done: list[str]
    failures: list[str]


# ================= Where it goes =================


def suggest(sources: list[str], folder: str) -> str:
    """The name an archive is offered under: that of the one thing picked, or of the
    folder they are in when there are several. Without the extension."""
    name = _name_for(sources[0]) if len(sources) == 1 else os.path.basename(folder.rstrip("/"))
    # the root has no name of its own
    return name if name.strip() else "Archive"


def _name_for(source: str) -> str:
    """A folder's name, or a file's without its extension."""
    source = source.rstrip("/")
    if os.path.isdir(source):
        return os.path.basename(source)
    # ".gitignore" is all extension, and would leave nothing
    name = os.path.splitext(os.path.basename(source))[0]
    return name or os.path.basename(source)


def resolve(typed: str | None, folder: str, name: str) -> tuple[str | None, str | None]:
    """Reads what was typed for the archive and says which file is meant: (path, None),
    or (None, why there cannot be one). A name alone goes in the folder on offer; a
    folder alone takes the name on offer; ".zip" is added where it was left off. Total
    Commander's "zip:" in front is taken as read.
    """
    path = (typed or "").strip().strip('"').strip()

    # "zip:" names the packer. Two or more letters before the colon is a packer (the C#
    # told it from a one-letter drive; on Linux any single letter is just a name).
    colon = path.find(":")
    if colon >= 2 and path[:colon].isalnum():
        if path[:colon].lower() != "zip":
            return None, f'Only zip files can be made, not "{path[:colon]}".'
        path = path[colon + 1 :].strip()

    if not path:
        return None, "Say what the zip file is to be called."

    if not path.startswith("/"):
        path = os.path.join(folder, path)

    if path.endswith("/") or os.path.isdir(path):
        path = os.path.join(path, name + ".zip")

    extension = os.path.splitext(path)[1]
    if extension.lower() in _OTHER_ARCHIVES:
        return None, f"Only zip files can be made, not {extension.lower()}."

    # "report.v2" is a name with a dot in it, and wants its .zip as much as any
    if not zip_folder.is_zip(path):
        path += ".zip"

    path = os.path.normpath(path)

    if "\0" in path:
        return None, f"That is not a path a file can have:\n{path}"

    if zip_folder.locate(os.path.dirname(path)) is not None:
        return None, "That is inside a zip file, and nothing can be put into one from here."

    return path, None


# ================= What goes in =================


def plan(sources: list[str], archive: str, options: PackOptions) -> list[PackPlan]:
    """Works out what each archive would hold, without writing anything. One plan, unless
    an archive was asked for each thing picked: then one for each, in the folder the
    archive was to go in and named after the thing itself."""
    if not options.separate:
        return [_plan_one(sources, archive, options)]

    folder = os.path.dirname(archive)
    taken: set[str] = set()
    plans = []

    for source in sources:
        name = _name_for(source)
        path = os.path.join(folder, name + ".zip")
        # "notes.txt" and "notes.doc" would both be notes.zip
        n = 2
        while path in taken:
            path = os.path.join(folder, f"{name} ({n}).zip")
            n += 1
        taken.add(path)
        plans.append(_plan_one([source], path, options))

    return plans


def _same(a: str, b: str) -> bool:
    return os.path.abspath(a) == os.path.abspath(b)


def _reason(ex: BaseException) -> str:
    if isinstance(ex, OSError) and ex.strerror:
        return ex.strerror
    return str(ex) or type(ex).__name__


def _plan_one(sources: list[str], archive: str, options: PackOptions) -> PackPlan:
    files: list[PackFile] = []
    folders: list[PackFile] = []
    refused: list[PackRefusal] = []
    names: set[str] = set()  # case-sensitive: Linux tells them apart on the way back out
    tops: list[str] = []

    def add_file(path: str, entry: str, top: str) -> None:
        file_name = os.path.basename(path)
        # Packing a folder into itself would otherwise reach the archive half written,
        # and try to put it inside itself.
        if _same(path, archive) or _same(path, archive + _UNFINISHED):
            refused.append(PackRefusal(file_name, "it is the zip file being made", top))
            return
        if entry in names:
            refused.append(PackRefusal(file_name, "a file of that name is already going in", top))
            return
        try:
            size = os.stat(path).st_size  # through a link, to what it points at
        except OSError as ex:
            refused.append(PackRefusal(file_name, _reason(ex), top))
            return
        names.add(entry)
        files.append(PackFile(path, entry, size, top))

    def walk(folder: str, prefix: str, top: str) -> None:
        try:
            with os.scandir(folder) as it:
                inside = sorted(it, key=lambda e: e.name)
        except OSError as ex:
            refused.append(PackRefusal(os.path.basename(folder), _reason(ex), top))
            return

        # An empty folder has no file to bring its name along, so it gets an entry of
        # its own - where paths are kept at all.
        if not inside and options.keep_paths and prefix + "/" not in names:
            names.add(prefix + "/")
            folders.append(PackFile(folder, prefix + "/", 0, top))

        for item in inside:
            entry = prefix + "/" + item.name if options.keep_paths else item.name
            try:
                if item.is_dir(follow_symlinks=False):
                    walk(item.path, prefix + "/" + item.name, top)
                elif item.is_symlink():
                    if item.is_dir():
                        # A link can lead anywhere, back to a folder above it included.
                        refused.append(PackRefusal(
                            item.name, "it is a link to another folder, and is not followed", top))
                    elif item.is_file():
                        add_file(item.path, entry, top)  # packed as what it points at
                    else:
                        refused.append(PackRefusal(item.name, "it is a link to something that is not there", top))
                elif item.is_file(follow_symlinks=False):
                    add_file(item.path, entry, top)
                else:
                    # a pipe, socket or device: reading one could wait forever
                    refused.append(PackRefusal(item.name, "it is not an ordinary file", top))
            except OSError as ex:
                refused.append(PackRefusal(item.name, _reason(ex), top))

    for source in sources:
        top = source.rstrip("/") or source
        tops.append(top)
        base = os.path.basename(top)
        try:
            if os.path.isdir(top):
                if options.recurse:
                    walk(top, base, top)
            elif os.path.isfile(top):
                add_file(top, base, top)
            elif os.path.lexists(top):
                refused.append(PackRefusal(base, "it is not an ordinary file", top))
            else:
                refused.append(PackRefusal(base, "it is no longer there", top))
        except OSError as ex:
            refused.append(PackRefusal(base, _reason(ex), top))

    return PackPlan(archive, tops, files, folders, refused)


# ================= Packing =================


def pack(plans: list[PackPlan], level: CompressionLevel, progress: FileOpProgress | None = None) -> PackOutcome:
    """Carries out the plans, an archive at a time. A file that cannot be read is noted
    and the rest go on; one that fails part way takes its archive with it, since an
    archive holding half a file looks like the real thing."""
    failures: list[str] = []
    made: list[str] = []
    done: list[str] = []
    packed = 0
    cancelled = False

    if progress:
        progress.started()

    try:
        total = max(1, sum(p.bytes for p in plans))
        before = 0

        for p in plans:
            if progress and progress.cancel_requested:
                cancelled = True
                break

            failures.extend(f"{r.name}: {r.why}" for r in p.refused)

            if not p.empty:
                spoiled = {r.top for r in p.refused}
                went, cancelled = _write(p, level, progress, before, total, failures, spoiled)

                if went is not None:
                    made.append(p.archive)
                    packed += sum(1 for f in went if not f.entry.endswith("/"))
                    done.extend(top for top in p.sources
                                if top not in spoiled and any(f.top == top for f in went))

            before += p.bytes
            if progress:
                progress.advanced(before / total)

            if cancelled:
                break
    finally:
        if progress:
            progress.finished()

    return PackOutcome(packed, cancelled, made, done, failures)


def _attributes(st: os.stat_result, name: str) -> int:
    """Unix mode in the high 16 bits; in the low byte the DOS bits a zip file has room
    for that mean anything here: read-only, and hidden for a dot name."""
    dos = 0
    if not st.st_mode & 0o222:
        dos |= 0x01
    if name.startswith("."):
        dos |= 0x02
    if stat.S_ISDIR(st.st_mode):
        dos |= 0x10
    return (st.st_mode & 0xFFFF) << 16 | dos


def _stamp(mtime: float) -> tuple[int, int, int, int, int, int]:
    """A zip file's dates run from 1980 to 2107, and one outside that cannot be written."""
    try:
        t = time.localtime(mtime)
    except (OverflowError, OSError, ValueError):
        t = None
    if t is None:
        return (1980, 1, 1, 0, 0, 0) if mtime < 0 else (2107, 12, 31, 23, 59, 58)
    if t.tm_year < 1980:
        return (1980, 1, 1, 0, 0, 0)
    if t.tm_year > 2107:
        return (2107, 12, 31, 23, 59, 58)
    return tuple(t[:6])  # type: ignore[return-value]


def _write(p: PackPlan, level: CompressionLevel, progress: FileOpProgress | None, before: int,
           total: int, failures: list[str], spoiled: set[str]) -> tuple[list[PackFile] | None, bool]:
    """Writes one archive. spoiled (added to): what was picked and has had something
    under it left out. Returns (what is in the archive, or None when no archive came of
    it; whether it was called off)."""
    cancelled = False
    unfinished = p.archive + _UNFINISHED
    went: list[PackFile] = []
    lengths: dict[str, int] = {}
    whole = False
    method, compresslevel = _METHODS[level]

    try:
        os.makedirs(os.path.dirname(p.archive) or ".", exist_ok=True)

        with open(unfinished, "wb") as stream, zipfile.ZipFile(stream, "w") as zf:
            for folder in p.folders:
                try:
                    st = os.stat(folder.source)
                    info = zipfile.ZipInfo(folder.entry, _stamp(st.st_mtime))
                    info.external_attr = _attributes(st, os.path.basename(folder.source))
                except OSError:
                    info = zipfile.ZipInfo(folder.entry, _stamp(time.time()))
                    info.external_attr = (stat.S_IFDIR | 0o755) << 16 | 0x10
                zf.writestr(info, b"")
                went.append(folder)

            done = 0

            for file in p.files:
                if progress and progress.cancel_requested:
                    cancelled = True
                    break

                name = os.path.basename(file.source)
                if progress:
                    progress.item_started(name)

                # Opened before there is an entry for it: a file that cannot be read then
                # leaves no mark on the archive, and the others still go in.
                try:
                    src = open(file.source, "rb")
                except OSError as ex:
                    src = None
                    failures.append(f"{name}: {_reason(ex)}")
                    spoiled.add(file.top)

                if src is not None:
                    with src:
                        st = os.fstat(src.fileno())
                        info = zipfile.ZipInfo(file.entry, _stamp(st.st_mtime))
                        info.external_attr = _attributes(st, name)
                        info.compress_type = method
                        info.compress_level = compresslevel
                        info.file_size = st.st_size  # lets zipfile choose zip64 up front

                        def next_chunk() -> bytes:
                            # Said by name: what is caught below knows only the archive.
                            try:
                                return src.read(_CHUNK)
                            except OSError as ex:
                                raise OSError(f"{name} could not be read. {_reason(ex)}") from ex

                        written = 0
                        with zf.open(info, "w") as to:
                            while chunk := next_chunk():
                                to.write(chunk)
                                written += len(chunk)
                                if progress:
                                    progress.advanced((before + done + min(written, file.size)) / total)
                                    # A large file is given up part way, not seen through.
                                    if progress.cancel_requested:
                                        cancelled = True
                                        break
                        lengths[file.entry] = written

                    if not cancelled:
                        went.append(file)

                done += file.size
                if progress:
                    progress.advanced((before + done) / total)
                    progress.item_finished()

                if cancelled:
                    break

        if cancelled:
            return None, True

        # Nothing went in after all, every file having been refused on the way.
        if not went:
            return None, False

        # Read back before it is trusted: what a move takes away afterwards is gone.
        for missing in _missing(unfinished, went, lengths):
            failures.append(f"{os.path.basename(missing.source)}: it did not reach the zip file whole")
            spoiled.add(missing.top)
            went.remove(missing)

        os.replace(unfinished, p.archive)
        whole = True
        return went, False
    except Exception as ex:
        failures.append(f"{os.path.basename(p.archive)}: it was not made. {_reason(ex)}")
        return None, cancelled
    finally:
        if not whole:
            try:
                os.remove(unfinished)
            except OSError:
                pass


def _missing(archive: str, went: list[PackFile], lengths: dict[str, int]) -> list[PackFile]:
    """What should be in a finished archive and is not, or is not all there."""
    with zipfile.ZipFile(archive, "r") as zf:
        found: dict[str, int] = {}
        for info in zf.infolist():
            found.setdefault(info.filename, info.file_size)

    return [f for f in went
            if f.entry not in found or (f.entry in lengths and lengths[f.entry] != found[f.entry])]
