"""Unpacks zip files, after Total Commander's Unpack files.

Ported from DAZ Commander's Services/ZipUnpacker.cs. The copying out is zip_folder's,
the same as F5 from inside an archive; what this adds is working out which files, and
where they go.
"""

from __future__ import annotations

import dataclasses
import os
from dataclasses import dataclass, field

from . import zip_folder
from .progress import FileOpProgress, Part
from .zip_folder import ZipCopy, ZipLocation, ZipOutcome, ZipPlan


@dataclass(frozen=True)
class UnpackOptions:
    """What the unpack dialog was told, a field to each of its boxes."""

    # Which files to take out, as masks: "*.txt;*.md", or "*.*" for all of them.
    mask: str = "*.*"
    # Files come out into the folders they were stored in. Without this they all land in
    # the one folder, whatever folder they were in.
    keep_paths: bool = True
    # What is there already is replaced without asking.
    overwrite: bool = False
    # Each archive goes into a folder of its own, named after it.
    own_folder: bool = False


@dataclass(frozen=True)
class UnpackPlan:
    """One archive's part in an unpack: where it is going, and what did not make the
    cut. dropped: entries whose names another file had already taken, once their folders
    were left behind."""

    plan: ZipPlan
    folder: str
    dropped: list[str] = field(default_factory=list)


def resolve(typed: str | None, folder: str) -> tuple[str | None, str | None]:
    """Reads the folder that was typed: (path, None) or (None, why not). A relative one
    is taken from the folder on offer, and one inside a zip file is refused, since
    nothing can be put into one."""
    path = (typed or "").strip().strip('"').strip()
    if not path:
        return None, "Say which folder to unpack into."

    if not path.startswith("/"):
        path = os.path.join(folder, path)

    # "/out/" and "/out" are one folder; "/" stays "/"
    path = os.path.normpath(path)

    if "\0" in path:
        return None, f"That is not a folder that can be made:\n{path}"

    if os.path.isfile(path):
        return None, f"That is a file, not a folder:\n{path}"

    if zip_folder.locate(path) is not None:
        return None, "That is inside a zip file, and nothing can be put into one from here."

    return path, None


def everything(archive: ZipLocation) -> list[str]:
    """Everything at the top of an archive, which is what unpacking the whole of it asks for."""
    return [i.file_name for i in zip_folder.list_folder(archive, show_hidden=True) if not i.is_parent]


def own_folder_for(target: str, source: ZipLocation) -> str:
    """The folder an archive goes into when each has its own: its name, without ".zip"."""
    return os.path.join(target, os.path.splitext(os.path.basename(source.archive))[0])


def plan(source: ZipLocation, names: list[str], target: str, options: UnpackOptions) -> UnpackPlan:
    """Works out where everything would go, without writing anything. names: what to
    take out, at the level of the archive `source` is at."""
    from .file_search import FileMask  # ported elsewhere; imported when first needed

    folder = own_folder_for(target, source) if options.own_folder else target
    whole = zip_folder.plan(source, names, folder, into_folder=True)

    mask = FileMask(options.mask)
    files = [f for f in whole.files if mask.matches(os.path.basename(f.to))]

    # Folders come along only for everything: with a mask, an empty folder is not one of
    # the files asked for, and one holding them is made on the way anyway.
    folders = list(whole.folders) if options.keep_paths and mask.matches_everything else []

    dropped: list[str] = []

    if not options.keep_paths:
        taken: set[str] = set()
        flat: list[ZipCopy] = []
        for f in files:
            to = os.path.join(folder, os.path.basename(f.to))
            # two "readme.txt" from two folders cannot both be the one in this folder
            if to in taken:
                dropped.append(f.entry)
            else:
                taken.add(to)
                flat.append(dataclasses.replace(f, to=to))
        files = flat

    return UnpackPlan(ZipPlan(source, files, folders, list(whole.refused)), folder, dropped)


def unpack(plans: list[UnpackPlan], overwrite: bool, progress: FileOpProgress | None = None) -> ZipOutcome:
    """Carries out the plans, an archive at a time, reporting to the one progress box as
    though they were a single job."""
    copied = skipped = 0
    cancelled = False
    failures = [f"{name}: another file of that name is already coming out"
                for p in plans for name in p.dropped]

    if progress:
        progress.started()

    try:
        total = float(max(1, sum(p.plan.bytes for p in plans)))
        before = 0.0

        for p in plans:
            if progress and progress.cancel_requested:
                cancelled = True
                break

            share = p.plan.bytes / total
            part = Part(progress, before / total, share) if progress else None

            outcome = zip_folder.extract(p.plan, overwrite, part)

            copied += outcome.copied
            skipped += outcome.skipped
            failures.extend(outcome.failures)

            before += p.plan.bytes
            if outcome.cancelled:
                cancelled = True
                break
    finally:
        if progress:
            progress.finished()

    return ZipOutcome(copied, skipped, cancelled, failures)
