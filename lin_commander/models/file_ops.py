"""Copying, moving, deleting, renaming and making folders.

Ported from DAZ Commander's Services/FileOperations.cs and
Interop/ShellFileOperation.cs. On Windows those hand the work to the shell's
copy engine (IFileOperation); Linux has no such thing, so this is an engine of
its own that keeps the Windows semantics for what the UI passes it:

* a target that is an existing folder takes each source inside it under its
  own name;
* a single source with a target that is not an existing folder is a
  copy-and-rename to that path;
* several sources with a missing target make that folder and go inside it;
* copying an item into the folder it is already in makes "name - Copy.ext",
  then "name - Copy (2).ext", rather than clashing with itself.

The engine is split in two so the UI can ask about clashes in between:
``plan_transfer`` walks the sources and says what would be written where,
``run_transfer`` does it. Nothing here touches GTK; progress goes to a
:class:`FileOpProgress`, from whichever thread the caller runs this on.
"""

from __future__ import annotations

import os
import shutil
import stat
from dataclasses import dataclass, field

from .progress import FileOpProgress

CHUNK = 1024 * 1024
"""How much is copied between two looks at the cancel button."""

_PART_SUFFIX = ".lc-part"


# ================= Planning =================


@dataclass
class TransferPlan:
    """What a copy or move would write, worked out before anything is touched."""

    files: list[tuple[str, str, int]] = field(default_factory=list)
    """(source, destination, size) for every file and symlink, in order."""

    folders: list[str] = field(default_factory=list)
    """Destination folders to make, parents before children, empty ones too."""

    sources: list[str] = field(default_factory=list)
    target: str = ""

    refused: list[str] = field(default_factory=list)
    """Things that will not be done, as "name: reason"."""

    tops: list[tuple[str, str]] = field(default_factory=list)
    """(source, destination) for each top-level item that is going ahead."""

    def clashes(self) -> list[str]:
        """Destination files that are already there."""
        return [dst for _src, dst, _size in self.files
                if os.path.lexists(dst) and not _is_real_dir(dst)]

    @property
    def total_bytes(self) -> int:
        return sum(size for _s, _d, size in self.files)


def _is_real_dir(path: str) -> bool:
    """A folder, and not a symlink to one."""
    return os.path.isdir(path) and not os.path.islink(path)


def _clean(path: str) -> str:
    return os.path.normpath(os.path.abspath(path))


def _reason(exc: BaseException) -> str:
    if isinstance(exc, OSError) and exc.strerror:
        return exc.strerror
    return str(exc) or type(exc).__name__


def copy_name(path: str) -> str:
    """The first free "name - Copy.ext", "name - Copy (2).ext" next to ``path``,
    as Windows names a copy made into the folder its original is in."""
    folder, name = os.path.split(path)
    if _is_real_dir(path):
        stem, ext = name, ""
    else:
        stem, ext = os.path.splitext(name)
    n = 1
    while True:
        suffix = " - Copy" if n == 1 else f" - Copy ({n})"
        candidate = os.path.join(folder, f"{stem}{suffix}{ext}")
        if not os.path.lexists(candidate):
            return candidate
        n += 1


def _inside(child: str, parent: str) -> bool:
    """Whether ``child`` is ``parent`` or somewhere below it, symlinks resolved."""
    child = os.path.realpath(child)
    parent = os.path.realpath(parent)
    return child == parent or child.startswith(parent.rstrip("/") + "/")


def plan_transfer(sources: list[str], target: str, move: bool = False) -> TransferPlan:
    """Works out what copying (or moving) ``sources`` to ``target`` would write.

    ``move`` only changes one thing: moving an item onto itself is refused
    instead of making a " - Copy" of it.
    """
    srcs = [_clean(s) for s in sources if s]
    target = _clean(target)
    plan = TransferPlan(sources=srcs, target=target)
    if not srcs:
        return plan

    if os.path.isdir(target):
        pairs = [(s, os.path.join(target, os.path.basename(s))) for s in srcs]
    elif len(srcs) == 1:
        pairs = [(srcs[0], target)]
        parent = os.path.dirname(target)
        if os.path.lexists(parent) and not os.path.isdir(parent):
            plan.refused.append(f"{os.path.basename(srcs[0])}: "
                                f"{os.path.basename(parent)} is not a folder")
            return plan
        _add_missing_parents(plan, parent)
    else:
        if os.path.lexists(target):
            plan.refused.append(f"{os.path.basename(target)}: is a file, not a folder "
                                "to copy into")
            return plan
        _add_missing_parents(plan, target)
        pairs = [(s, os.path.join(target, os.path.basename(s))) for s in srcs]

    for src, dst in pairs:
        name = os.path.basename(src) or src
        if not os.path.lexists(src):
            plan.refused.append(f"{name}: it is not there any more")
            continue
        if src == "/":
            plan.refused.append("/: the root folder cannot be copied")
            continue

        if dst == src:
            if move:
                plan.refused.append(f"{name}: it is already there")
                continue
            dst = copy_name(src)

        if _is_real_dir(src) and _inside(os.path.dirname(dst), src):
            plan.refused.append(f"{name}: a folder cannot be copied into itself")
            continue

        plan.tops.append((src, dst))
        _plan_item(plan, src, dst)

    return plan


def _add_missing_parents(plan: TransferPlan, folder: str) -> None:
    missing = []
    while folder and not os.path.lexists(folder):
        missing.append(folder)
        up = os.path.dirname(folder)
        if up == folder:
            break
        folder = up
    plan.folders.extend(reversed(missing))


def _plan_item(plan: TransferPlan, src: str, dst: str) -> None:
    name = os.path.basename(dst)
    try:
        st = os.lstat(src)
    except OSError as exc:
        plan.refused.append(f"{os.path.basename(src)}: {_reason(exc)}")
        return

    if stat.S_ISDIR(st.st_mode):
        if os.path.lexists(dst) and not _is_real_dir(dst):
            plan.refused.append(f"{name}: a file of that name is in the way")
            return
        plan.folders.append(dst)
        try:
            with os.scandir(src) as it:
                entries = sorted(it, key=lambda e: e.name)
        except OSError as exc:
            plan.refused.append(f"{os.path.basename(src)}: {_reason(exc)}")
            return
        for entry in entries:
            _plan_item(plan, entry.path, os.path.join(dst, entry.name))
        return

    if _is_real_dir(dst):
        plan.refused.append(f"{name}: a folder of that name is in the way")
        return
    size = 0 if stat.S_ISLNK(st.st_mode) else st.st_size
    plan.files.append((src, dst, size))


# ================= Running =================


@dataclass
class TransferOutcome:
    done: int = 0
    skipped: int = 0
    cancelled: bool = False
    failures: list[str] = field(default_factory=list)
    made: list[str] = field(default_factory=list)
    """Top-level destination paths created or written."""

    @property
    def succeeded(self) -> bool:
        return not self.cancelled and not self.failures


class _Cancelled(Exception):
    pass


def _under(path: str, top: str) -> bool:
    return path == top or path.startswith(top.rstrip("/") + "/")


def run_transfer(plan: TransferPlan, move: bool, overwrite: bool,
                 progress: FileOpProgress | None = None) -> TransferOutcome:
    """Carries out a plan. Refusals recorded in the plan are not repeated as
    failures; the caller has them in ``plan.refused`` already."""
    progress = progress or FileOpProgress()
    out = TransferOutcome()
    touched: set[str] = set()

    total = plan.total_bytes + len(plan.files)
    moved_bytes = 0

    def report(extra: int = 0) -> None:
        if total:
            progress.advanced(min(1.0, (moved_bytes + extra) / total))

    progress.started()
    try:
        files = list(plan.files)
        folders = list(plan.folders)

        # The fast path: a move within one filesystem is a rename.
        if move:
            for src, dst in plan.tops:
                if progress.cancel_requested:
                    out.cancelled = True
                    return out
                if os.path.lexists(dst) or not _same_fs(src, dst):
                    continue
                if _partly_refused(plan, src, dst):
                    continue
                mine = [f for f in files if _under(f[1], dst)]
                try:
                    os.rename(src, dst)
                except OSError:
                    continue        # EXDEV and the like: copy it instead
                progress.item_started(os.path.basename(src))
                files = [f for f in files if not _under(f[1], dst)]
                folders = [d for d in folders if not _under(d, dst)]
                out.done += len(mine)
                moved_bytes += sum(size for _s, _d, size in mine) + len(mine)
                touched.add(dst)
                report()
                progress.item_finished()

        failed_folders: list[str] = []
        for folder in folders:
            try:
                os.makedirs(folder, exist_ok=True)
                _mark(plan, folder, touched)
            except OSError as exc:
                failed_folders.append(folder)
                out.failures.append(f"{os.path.basename(folder)}: {_reason(exc)}")

        for src, dst, size in files:
            if progress.cancel_requested:
                out.cancelled = True
                break
            name = os.path.basename(src)
            progress.item_started(name)
            try:
                if os.path.lexists(dst):
                    if not overwrite:
                        out.skipped += 1
                        continue
                    if _is_real_dir(dst):
                        out.failures.append(f"{name}: a folder of that name is in the way")
                        continue
                try:
                    _copy_one(src, dst, progress, report)
                except _Cancelled:
                    out.cancelled = True
                    break
                except OSError as exc:
                    out.failures.append(f"{name}: {_reason(exc)}")
                    continue
                out.done += 1
                _mark(plan, dst, touched)
                if move:
                    try:
                        os.unlink(src)
                    except OSError as exc:
                        out.failures.append(
                            f"{name}: copied, but the original could not be removed: "
                            f"{_reason(exc)}")
            finally:
                moved_bytes += size + 1
                report()
                progress.item_finished()

        # Folder times last, deepest first: writing into them changed them.
        made_dirs = set(folders) - set(failed_folders)
        for folder in reversed(folders):
            if folder not in made_dirs:
                continue
            for src, dst in plan.tops:
                if _under(folder, dst) and _is_real_dir(src):
                    try:
                        shutil.copystat(src + folder[len(dst):], folder)
                    except OSError:
                        pass
                    break

        if move:
            for src, dst in plan.tops:
                if _is_real_dir(src):
                    _remove_emptied(src, dst)

        out.made = [dst for _src, dst in plan.tops if dst in touched]
        return out
    finally:
        progress.finished()


def _mark(plan: TransferPlan, path: str, touched: set[str]) -> None:
    for _src, dst in plan.tops:
        if _under(path, dst):
            touched.add(dst)
            return


def _partly_refused(plan: TransferPlan, src: str, dst: str) -> bool:
    """Whether planning turned down anything inside a top-level item, in which
    case it is moved piece by piece so the refused part stays behind."""
    planned = {s for s, _d, _z in plan.files if _under(s, src)}
    if not _is_real_dir(src):
        return src not in planned
    for root, dirs, names in os.walk(src):
        for n in names:
            if os.path.join(root, n) not in planned:
                return True
        for d in dirs:
            p = os.path.join(root, d)
            if os.path.islink(p) and p not in planned:
                return True
    return False


def _same_fs(src: str, dst: str) -> bool:
    try:
        a = os.lstat(src).st_dev
        parent = os.path.dirname(dst)
        while parent and not os.path.exists(parent):
            parent = os.path.dirname(parent)
        return a == os.stat(parent or "/").st_dev
    except OSError:
        return False


def _copy_one(src: str, dst: str, progress: FileOpProgress, report) -> None:
    """Copies a file or symlink by way of a temporary name beside the
    destination, so a cancelled or failed copy leaves neither half a file nor a
    damaged old one."""
    folder, name = os.path.split(dst)
    part = os.path.join(folder, f".{name}{_PART_SUFFIX}")
    try:
        if os.path.islink(src):
            if os.path.lexists(part):
                os.unlink(part)
            os.symlink(os.readlink(src), part)
        else:
            written = 0
            with open(src, "rb") as fin, open(part, "wb") as fout:
                while True:
                    if progress.cancel_requested:
                        raise _Cancelled()
                    chunk = fin.read(CHUNK)
                    if not chunk:
                        break
                    fout.write(chunk)
                    written += len(chunk)
                    report(written)
            try:
                shutil.copystat(src, part)
            except OSError:
                pass        # some filesystems (vfat, smb) refuse modes
        if os.path.islink(src):
            try:
                shutil.copystat(src, part, follow_symlinks=False)
            except (OSError, NotImplementedError):
                pass
        os.replace(part, dst)
    except BaseException:
        try:
            if os.path.lexists(part):
                os.unlink(part)
        except OSError:
            pass
        raise


def _remove_emptied(src: str, dst: str) -> None:
    """Removes the folders of a moved tree that are empty now and whose copy is
    there. Anything left in them - a skipped or failed file - keeps them."""
    for root, dirs, _names in os.walk(src, topdown=False):
        rel = os.path.relpath(root, src)
        counterpart = dst if rel == "." else os.path.join(dst, rel)
        if not _is_real_dir(counterpart):
            continue
        try:
            os.rmdir(root)
        except OSError:
            pass


# ================= Deleting =================


def delete(paths: list[str], to_trash: bool,
           progress: FileOpProgress | None = None) -> TransferOutcome:
    """Deletes to the XDG trash (recoverable) or for good. A trash that fails
    is reported, never turned into a permanent delete."""
    progress = progress or FileOpProgress()
    out = TransferOutcome()
    progress.started()
    try:
        total = len(paths)
        for i, path in enumerate(paths):
            if progress.cancel_requested:
                out.cancelled = True
                break
            path = path.rstrip("/") or "/"
            name = os.path.basename(path) or path
            progress.item_started(name)
            try:
                if path == "/":
                    out.failures.append("/: the root folder cannot be deleted")
                elif to_trash:
                    error = _trash(path)
                    if error:
                        out.failures.append(f"{name}: {error}")
                    else:
                        out.done += 1
                else:
                    try:
                        if _is_real_dir(path):
                            shutil.rmtree(path)
                        else:
                            os.unlink(path)
                        out.done += 1
                    except OSError as exc:
                        out.failures.append(f"{name}: {_reason(exc)}")
            finally:
                progress.advanced((i + 1) / total)
                progress.item_finished()
        return out
    finally:
        progress.finished()


def _trash(path: str) -> str | None:
    import gi
    gi.require_version("Gio", "2.0")
    from gi.repository import Gio, GLib

    try:
        Gio.File.new_for_path(path).trash(None)
        return None
    except GLib.Error as exc:
        return exc.message


# ================= Rename, new folder =================


def rename(full_path: str, new_name: str) -> str | None:
    """In-place rename. None on success, otherwise the error message."""
    try:
        path = os.path.normpath(full_path)
        if path == "/" or os.path.dirname(path) == path:
            return "Cannot rename the root folder."
        if not new_name or not new_name.strip():
            return "The name cannot be empty."
        if "/" in new_name or "\0" in new_name:
            return 'A name cannot contain "/".'
        if new_name in (".", ".."):
            return f'"{new_name}" cannot be used as a name.'

        target = os.path.join(os.path.dirname(path), new_name)
        if target == path:
            return None
        if not os.path.lexists(path):
            return "The file or folder is not there any more."
        if os.path.lexists(target):
            # On a case-blind filesystem "a.txt" -> "A.txt" finds itself.
            same = False
            try:
                same = os.path.samefile(path, target) and not os.path.islink(target)
                same = same and os.lstat(path).st_ino == os.lstat(target).st_ino
            except OSError:
                pass
            if not same:
                return "A file or folder with that name already exists."
        os.rename(path, target)
        return None
    except OSError as exc:
        return _reason(exc)


def create_directory(parent: str, name: str) -> str | None:
    """Makes a folder, intermediate levels included. None on success."""
    try:
        if not name or not name.strip():
            return "The name cannot be empty."
        path = os.path.join(parent, name)
        if os.path.lexists(path) and not os.path.isdir(path):
            return "A file with that name already exists."
        os.makedirs(path, exist_ok=True)
        return None
    except OSError as exc:
        return _reason(exc)


__all__ = [
    "TransferPlan", "TransferOutcome", "plan_transfer", "run_transfer",
    "delete", "rename", "create_directory", "copy_name", "CHUNK",
]
