"""The file commands of the main window: view, edit, copy, move, pack,
unpack, delete, find, new folder, multi-rename, properties, and the panel
commands. Ported from the "File commands" and "Panel commands" regions of
DAZ Commander's MainWindow.xaml.cs.

Long work runs on a worker thread with a floating progress box; its result
comes back to the main loop through progress.run_in_background.
"""

from __future__ import annotations

import os

from gi.repository import Gdk, GLib

from ..models import file_ops, lister, shell
from ..models import zip_folder, zip_packer, zip_unpacker
from ..models.settings import Shortcut
from . import progress
from .dialogs import base as dialogs
from .progress import ProgressBox, run_in_background


def counted(count: int, what: str) -> str:
    return f"1 {what}" if count == 1 else f"{count:,} {what}s"


def listed(lines: list[str]) -> str:
    """The first few of a list of things that went wrong, and how many more."""
    shown = "\n".join(lines[:6])
    return f"{shown}\n... and {len(lines) - 6:,} more" if len(lines) > 6 else shown


class CommandsMixin:
    # ================= Guards =================

    def read_only_here(self, what: str) -> bool:
        """Says why not, and returns True, inside a zip file or a share list."""
        if self.active.in_share_list:
            self.warn(f"{what} is not possible in a computer's list of shared folders.\n\n"
                      "Open one of the shared folders first. Sharing a new one is done on "
                      "the computer that has it.")
            return True
        if not self.active.in_archive:
            return False
        self.warn(f"{what} is not possible inside a zip file.\n\n"
                  "A zip file can be looked into and copied out of, with F5. To change what is in "
                  "it, copy it out first.")
        return True

    # ================= View and edit =================

    def do_view(self):
        if self.active.scratchpad_visible:
            return
        path = self.active.readable_cursor_file()
        if path is None:
            return
        from .dialogs import viewer

        try:
            viewer.show(self, path)
        except Exception as error:
            self.warn(f"Cannot view file:\n{_message(error)}")

    def do_edit(self):
        item = self.active.cursor_item
        if item is None or item.is_directory:
            return
        # An editor would be given a temporary copy, and what was saved to it would go nowhere.
        if self.read_only_here("Editing a file"):
            return
        try:
            shell.edit(item.full_path, self.settings.editor)
        except shell.LaunchError as error:
            self.warn(f"Cannot start editor:\n{error}")

    # ================= Copy and move =================

    def do_transfer(self, move: bool):
        items = self.active.get_action_items()
        if not items:
            return
        if move and self.read_only_here("Moving files out"):
            return
        verb = "Move" if move else "Copy"
        if self.other.in_share_list:
            self.warn("The other pane shows a computer's shared folders, not a folder.\n\n"
                      f"Open one of them there first, then {verb.lower()} into it.")
            return

        destination = self.other.real_folder
        # A single item gets a full target path, so the dialog doubles as copy-and-rename.
        initial = os.path.join(destination, items[0].file_name) if len(items) == 1 \
            else destination.rstrip("/") + "/"
        prompt = f'{verb} "{items[0].file_name}" to:' if len(items) == 1 \
            else f"{verb} {len(items)} selected items to:"
        target = dialogs.ask(self, verb, prompt, initial)
        if target is None or not target.strip():
            return
        target = os.path.expanduser(target.strip())
        if not os.path.isabs(target):
            target = os.path.join(self.active.real_folder, target)

        if zip_folder.locate(target) is not None:
            self.warn("That is inside a zip file, and nothing can be put into one from here.\n\n" + target)
            return

        names = [i.file_name for i in items]
        mark = progress.mark()

        if self.active.archive is not None:
            self._copy_out_of(self.active.archive, names, target,
                              lambda ok: self.show_where_it_landed(target, names, ok, progress.appeared_since(mark)))
            return

        sources = [i.full_path for i in items]
        self._run_transfer(sources, target, move,
                           lambda ok, appeared: self.show_where_it_landed(target, names, ok, appeared))

    def transfer_dropped(self, sources: list[str], folder: str, move: bool):
        """Files dragged onto a pane: no dialog, where they go was shown by where they were dropped."""
        names = [os.path.basename(p.rstrip("/")) for p in sources]
        self._run_transfer(list(sources), folder, move,
                           lambda ok, appeared: self.show_where_it_landed(folder, names, ok, appeared))

    def _run_transfer(self, sources, target, move, finished):
        verb = "Move" if move else "Copy"
        mark = progress.mark()

        def planned(plan, error):
            if error is not None:
                self.warn(f"{verb} failed:\n{_message(error)}")
                finished(False, False)
                return
            if plan.refused:
                self.warn(f"{counted(len(plan.refused), 'item')} cannot be "
                          f"{'moved' if move else 'copied'}:\n\n{listed(plan.refused)}")
                if not plan.files and not plan.folders and not getattr(plan, "tops", None):
                    finished(False, False)
                    return

            overwrite = True
            clashes = plan.clashes()
            if clashes:
                what = (f'"{os.path.basename(clashes[0])}" is already there.' if len(clashes) == 1
                        else f'{len(clashes):,} of these files are already there, '
                             f'"{os.path.basename(clashes[0])}" among them.')
                overwrite = dialogs.confirm(
                    self,
                    f"{what}\n\nOverwrite replaces them. Cancel leaves them as they are and "
                    f"{'moves' if move else 'copies'} only what is not there yet.",
                    verb, "Overwrite")
                if not overwrite and len(clashes) == len(plan.files) and not plan.folders:
                    finished(False, False)
                    return

            box = ProgressBox("Moving" if move else "Copying")
            started = progress.mark()

            def done(outcome, error2):
                box.done()
                ok = error2 is None and outcome is not None and not outcome.cancelled and outcome.done + outcome.skipped > 0
                if error2 is not None:
                    self.warn(f"{verb} failed:\n{_message(error2)}")
                elif outcome.failures:
                    self.warn(f"{counted(len(outcome.failures), 'item')} could not be "
                              f"{'moved' if move else 'copied'}:\n\n{listed(outcome.failures)}")
                finished(ok or (outcome is not None and not outcome.failures and not outcome.cancelled),
                         progress.appeared_since(mark) or progress.appeared_since(started))

            run_in_background(lambda: file_ops.run_transfer(plan, move, overwrite, box), done)

        run_in_background(lambda: file_ops.plan_transfer(sources, target, move=move), planned)

    def show_where_it_landed(self, target: str, names: list[str], succeeded: bool, in_background: bool):
        """Lands the cursor on what was copied, in whichever pane shows where it
        went. One that went to the background leaves the cursor alone."""
        if in_background:
            self._catch_up_quietly()
            return
        if not names:
            self.refresh_both()
            return
        landed = lister.landing(target, names[0], single=len(names) == 1,
                                target_is_folder=os.path.isdir(target.strip()))
        self.refresh_both(landed)
        if succeeded and landed is not None:
            folder = landed[0]
            pane = next((p for p in (self.other, self.active)
                         if lister.same_folder(p.real_folder, folder)), None)
            if pane is None:
                return
            if len(names) > 1:
                pane.mark_names(names)
            self.set_active(pane)
            pane.focus_list()

    def _copy_out_of(self, archive, names, target, finished):
        """Copying out of a zip file: what would be overwritten is found first and asked about once."""

        def planned(plan, error):
            if error is not None:
                self.warn(f"Copy failed:\n{_message(error)}")
                finished(False)
                return
            overwrite = True
            clashes = plan.clashes()
            if clashes:
                what = (f'"{os.path.basename(clashes[0])}" is already there.' if len(clashes) == 1
                        else f'{len(clashes):,} of these files are already there, '
                             f'"{os.path.basename(clashes[0])}" among them.')
                overwrite = dialogs.confirm(
                    self,
                    f"{what}\n\nOverwrite replaces them with the ones from the zip file. Cancel leaves them as "
                    "they are and copies only what is not there yet.",
                    "Copy", "Overwrite")
                if not overwrite and len(clashes) == len(plan.files) and not plan.folders:
                    finished(False)
                    return
            box = ProgressBox("Copying")

            def done(outcome, error2):
                box.done()
                if error2 is not None:
                    self.warn(f"Copy failed:\n{_message(error2)}")
                    finished(False)
                    return
                if outcome.failures:
                    self.warn(f"{len(outcome.failures):,} could not be copied out of "
                              f"{os.path.basename(archive.archive)}:\n\n{listed(outcome.failures)}")
                finished(outcome.copied > 0 or (not plan.files and bool(plan.folders)))

            run_in_background(lambda: zip_folder.extract(plan, overwrite, box), done)

        run_in_background(lambda: zip_folder.plan(archive, names, target), planned)

    # ================= Pack and unpack =================

    def do_pack(self):
        items = self.active.get_action_items()
        if not items:
            return
        if self.active.in_archive:
            self.warn("Packing is not possible from inside a zip file.\n\n"
                      "What is in one is not on disk to be packed. Copy it out first, with F5.")
            return
        from .dialogs import pack as pack_dialog

        sources = [i.full_path for i in items]
        request = pack_dialog.ask(self, items, self.other.real_folder,
                                  zip_packer.suggest(sources, self.active.real_folder))
        if request is None:
            return

        def planned(plans, error):
            if error is not None:
                self.warn(f"Pack failed:\n{_message(error)}")
                return
            if all(p.empty for p in plans):
                why = [f"{r.name}: {r.why}" for p in plans for r in p.refused]
                self.warn(f"There is nothing to pack:\n\n{listed(why)}" if why else
                          "There is nothing to pack. Folders are left out unless their subdirectories are packed too.")
                return
            clashes = [p.archive for p in plans if not p.empty and p.clashes]
            if clashes:
                what = (f'"{os.path.basename(clashes[0])}" is already there. Overwrite replaces it'
                        if len(clashes) == 1 else
                        f'{len(clashes):,} of these zip files are already there, "{os.path.basename(clashes[0])}" '
                        "among them. Overwrite replaces each")
                if not dialogs.confirm(self, f"{what} with a new zip file, holding only what is being packed now. "
                                             "What is in it at the moment is not kept.", "Pack files", "Overwrite"):
                    return
            mark = progress.mark()
            box = ProgressBox("Packing")

            def packed(outcome, error2):
                box.done()
                if error2 is not None:
                    self.warn(f"Pack failed:\n{_message(error2)}")
                    return
                if outcome.failures:
                    self.warn(f"{len(outcome.failures):,} could not be packed:\n\n{listed(outcome.failures)}")
                landed = (os.path.dirname(outcome.made[0]), os.path.basename(outcome.made[0])) if outcome.made else None

                def after_take_away():
                    if progress.appeared_since(mark):
                        self._catch_up_quietly()
                    else:
                        self.active.refresh()
                        self.other.refresh(self._focus_for(self.other, landed))
                        self.active.focus_list()
                    if outcome.made:
                        self.flash_toolbar_message(
                            f"Packed {counted(outcome.packed, 'file')} into {os.path.basename(outcome.made[0])}"
                            if len(outcome.made) == 1 else
                            f"Packed {counted(outcome.packed, 'file')} into {len(outcome.made):,} zip files")

                # Only what went in whole: a folder with a file left out stays where it is.
                if request.options.move and not outcome.cancelled and outcome.done:
                    self._take_away_packed(outcome.done, after_take_away)
                else:
                    after_take_away()

            run_in_background(lambda: zip_packer.pack(plans, request.options.level, box), packed)

        run_in_background(lambda: zip_packer.plan(sources, request.archive, request.options), planned)

    def _take_away_packed(self, packed: list[str], then):
        """The second half of a move to an archive: to the Trash, where Total
        Commander deletes outright - the archive is the only copy there is."""
        box = ProgressBox("Deleting")

        def done(outcome, error):
            box.done()
            if error is not None or (outcome is not None and outcome.failures):
                detail = _message(error) if error is not None else listed(outcome.failures)
                self.warn(f"The zip file was made, but the originals could not be taken away:\n{detail}")
            then()

        run_in_background(lambda: file_ops.delete(packed, True, box), done)

    def do_unpack(self):
        jobs = []
        if self.active.archive is not None:
            inside = self.active.archive
            items = self.active.get_action_items()
            if not items:
                return
            jobs.append((inside, [i.file_name for i in items]))
            prompt = (f'Unpack "{items[0].file_name}" from {os.path.basename(inside.archive)} to:' if len(items) == 1
                      else f"Unpack {len(items):,} selected items from {os.path.basename(inside.archive)} to:")
        else:
            zips = [i for i in self.active.get_action_items() if not i.is_directory and zip_folder.is_zip(i.full_path)]
            if not zips:
                self.warn("Pick a zip file to unpack: mark it, or put the cursor on it.")
                return
            jobs.extend((zip_folder.ZipLocation(z.full_path, ""), None) for z in zips)
            prompt = f'Unpack "{zips[0].file_name}" to:' if len(zips) == 1 else f"Unpack {len(zips):,} zip files to:"

        from .dialogs import unpack as unpack_dialog

        request = unpack_dialog.ask(self, prompt, self.other.real_folder)
        if request is None:
            return
        failures: list[str] = []

        def make_plans():
            made = []
            for archive, names in jobs:
                # One archive that will not open must not cost the others.
                try:
                    made.append(zip_unpacker.plan(archive, names or zip_unpacker.everything(archive),
                                                  request.folder, request.options))
                except Exception as error:
                    failures.append(f"{os.path.basename(archive.archive)}: {_message(error)}")
            return made

        def planned(plans, error):
            if error is not None:
                self.warn(f"Unpack failed:\n{_message(error)}")
                return
            files = sum(len(p.plan.files) for p in plans)
            folders = sum(len(p.plan.folders) for p in plans)
            if files == 0 and folders == 0:
                failures.extend(d for p in plans for d in p.dropped)
                self.warn(f"There is nothing to unpack:\n\n{listed(failures)}" if failures
                          else f"There is nothing to unpack: no file matches {request.options.mask}")
                return
            overwrite = request.options.overwrite
            clashes = [c for p in plans for c in p.plan.clashes()]
            if not overwrite and clashes:
                what = (f'"{os.path.basename(clashes[0])}" is already there.' if len(clashes) == 1
                        else f'{len(clashes):,} of these files are already there, '
                             f'"{os.path.basename(clashes[0])}" among them.')
                overwrite = dialogs.confirm(
                    self, f"{what}\n\nOverwrite replaces them with the ones from the zip file. Cancel leaves them as "
                          "they are and unpacks only what is not there yet.", "Unpack files", "Overwrite")
                if not overwrite and len(clashes) == files and folders == 0:
                    return
            mark = progress.mark()
            box = ProgressBox("Unpacking")

            def unpacked(outcome, error2):
                box.done()
                if error2 is not None:
                    self.warn(f"Unpack failed:\n{_message(error2)}")
                    return
                first = next((p for p in plans if p.plan.files or p.plan.folders), None)
                landed = None
                if first is not None:
                    landed = (request.folder, os.path.basename(first.folder)) if request.options.own_folder \
                        else (request.folder, _first_name(first))
                if progress.appeared_since(mark):
                    self._catch_up_quietly()
                else:
                    self.refresh_both(landed)
                failures.extend(outcome.failures)
                if failures:
                    self.warn(f"{len(failures):,} could not be unpacked:\n\n{listed(failures)}")
                if outcome.copied > 0:
                    self.flash_toolbar_message(
                        f"Unpacked {counted(outcome.copied, 'file')}, left {outcome.skipped:,} that were there"
                        if outcome.skipped > 0 else f"Unpacked {counted(outcome.copied, 'file')}")
                if not progress.appeared_since(mark):
                    self.active.focus_list()

            run_in_background(lambda: zip_unpacker.unpack(plans, overwrite, box), unpacked)

        run_in_background(make_plans, planned)

    # ================= Delete =================

    def do_delete(self, to_trash: bool):
        if self.active.scratchpad_visible:
            return
        if self.read_only_here("Deleting"):
            return
        items = self.active.get_action_items()
        if not items:
            return
        what = f'"{items[0].file_name}"' if len(items) == 1 else f"{len(items)} selected items"
        how = "to the Trash" if to_trash else "permanently (cannot be undone)"
        if not dialogs.confirm(self, f"Delete {what} {how}?", "Delete", "Delete"):
            return
        sources = [i.full_path for i in items]
        mark = progress.mark()
        box = ProgressBox("Deleting")

        def done(outcome, error):
            box.done()
            if error is not None:
                self.warn(f"Delete failed:\n{_message(error)}")
            elif outcome.failures:
                self.warn(f"Delete failed:\n{listed(outcome.failures)}")
            if progress.appeared_since(mark):
                self._catch_up_quietly()
            else:
                self.refresh_both()

        run_in_background(lambda: file_ops.delete(sources, to_trash, box), done)

    # ================= Find, new folder, rename, properties =================

    def do_search(self):
        from .dialogs import search as search_dialog

        dialog = search_dialog.show(self, self.active.real_folder)
        if dialog.outcome == "goto" and dialog.chosen is not None:
            self.show_listing(self.active)
            folder = os.path.dirname(dialog.chosen.full_path)
            if folder:
                self.active.navigate(folder, dialog.chosen.file_name)
            self.active.focus_list()
        elif dialog.outcome == "feed":
            self.show_listing(self.active)
            self.active.show_results(list(dialog.all), f"Search results ({len(dialog.all):,})")
            self.active.focus_list()

    def do_new_folder(self):
        if self.active.scratchpad_visible:
            return
        if self.read_only_here("Making a folder"):
            return
        cursor = self.active.cursor_item
        # The folder under the cursor, fully selected, to keep, edit or wipe.
        suggested = cursor.file_name if cursor is not None and cursor.is_directory and not cursor.is_parent \
            else "New folder"
        name = dialogs.ask(self, "New folder", "Create directory:", suggested)
        if name is None or not name.strip():
            return
        error = file_ops.create_directory(self.active.real_folder, name.strip())
        if error is not None:
            self.warn(f"Cannot create directory:\n{error}")
            return
        self.active.refresh(os.path.basename(name.strip().rstrip("/")))
        self.active.focus_list()

    def do_multi_rename(self):
        items = self.active.get_action_items()
        if not items:
            return
        if self.read_only_here("Renaming"):
            return
        from .dialogs.multirename import MultiRenameWindow

        dialog = MultiRenameWindow(self, [i.full_path for i in items])
        dialog.run()
        if dialog.anything_renamed:
            self.refresh_both()

    def do_properties(self):
        item = self.active.cursor_item
        if item is None or item.is_parent or self.active.in_archive:
            return
        try:
            shell.show_properties(item.full_path)
        except shell.LaunchError as error:
            self.warn(str(error))

    # ================= Panel commands =================

    def _catch_up_quietly(self):
        """After background work: listings catch up, cursors, marks and filters stay."""
        self.left.resync()
        self.right.resync()

    def refresh_both(self, landed=None):
        self.left.refresh(self._focus_for(self.left, landed))
        self.right.refresh(self._focus_for(self.right, landed))

    @staticmethod
    def _focus_for(pane, landed):
        if landed is not None and lister.same_folder(pane.real_folder, landed[0]):
            return landed[1]
        return None

    def swap_panels(self):
        left = self.left.current_path
        self.left.navigate(self.right.current_path)
        self.right.navigate(left)
        self.active.focus_list()

    def match_panes(self):
        """The other pane shows the folder you are in; you stay where you were."""
        if not self.active.current_path:
            return
        self.other.navigate(self.active.current_path)
        self.active.focus_list()

    def target_equals_source(self):
        """Ctrl+Left/Right: the highlighted folder (or zip file) in the other pane."""
        cursor = self.active.cursor_item
        enterable = cursor is not None and not cursor.is_parent and (
            cursor.is_directory or (not self.active.in_archive and zip_folder.is_zip(cursor.full_path)))
        path = cursor.full_path if enterable else self.active.current_path
        self.other.navigate(path)
        self.active.focus_list()

    def toggle_hidden(self):
        show = not self.left.show_hidden
        self.left.show_hidden = self.right.show_hidden = show
        self._sync_menu_state()
        self.refresh_both()
        self.active.focus_list()
        self.schedule_save()

    # ================= Command line =================

    def run_command(self, command: str):
        working = self.active.real_folder
        if command.lower().startswith("cd ") or command.lower() == "cd":
            target = command[2:].strip().strip('"') or GLib.get_home_dir()
            target = os.path.expanduser(target)
            if not os.path.isabs(target) and not target.startswith("//"):
                target = os.path.join(self.active.current_path, target)
            self.show_listing(self.active)
            self.active.navigate(target)
            self.active.focus_list()
            return
        try:
            shell.run_command_line(command, working, self.settings.terminal)
        except shell.LaunchError as error:
            self.warn(f"Cannot run command:\n{error}")

    # ================= Shortcuts =================

    def run_shortcut(self, shortcut: Shortcut):
        """A folder (or zip file) shows in the active pane; anything else is run."""
        try:
            if self.opens_in_pane(shortcut):
                self.open_folder(shortcut.target)
                return
            shell.run(shortcut.target, shortcut.arguments, self.active.real_folder)
        except shell.LaunchError as error:
            self.warn(f'Cannot run "{shortcut.label}":\n{error}')

    def open_with(self, shortcut: Shortcut, paths: list[str]):
        if not paths:
            return
        from .window import shortcut_label_for

        try:
            shell.open_with(shortcut.target, shortcut.argv_for(paths), os.path.dirname(paths[0]))
            what = os.path.basename(paths[0]) if len(paths) == 1 else f"{len(paths)} items"
            self.flash_toolbar_message(f"Opened {what} in {shortcut_label_for(shortcut.target)}")
        except shell.LaunchError as error:
            self.warn(f'Cannot open that with "{shortcut.label}":\n{error}')

    def open_folder(self, folder: str):
        """A link, not a switch: shows its folder in the active pane every time."""
        self.show_listing(self.active)
        self.active.navigate(folder)
        self.active.focus_list()

    def show_listing(self, pane):
        """Gives a pane its listing back if it is showing the scratchpad."""
        if not pane.scratchpad_visible:
            return
        active = self.active
        pane.show_scratchpad(False)
        self._active = None
        self.set_active(active)
        self.show_toggles()

    # ================= Clipboard, terminal, file manager =================

    def copy_to_clipboard(self, full_path: bool):
        items = self.active.get_action_items()
        if not items:
            return
        text = "\n".join(i.full_path if full_path else i.file_name for i in items)
        display = Gdk.Display.get_default()
        if display is None:
            self.warn("There is no clipboard to copy to.")
            return
        display.get_clipboard().set(text)
        if len(items) == 1:
            self.flash_toolbar_message(f"Copied full path of {items[0].file_name}" if full_path
                                       else f"Copied name: {items[0].file_name}")
        else:
            self.flash_toolbar_message(f"Copied {len(items)} {'full paths' if full_path else 'names'}")

    def open_console(self):
        try:
            shell.open_terminal(self.active.real_folder, self.settings.terminal)
        except shell.LaunchError as error:
            self.warn(str(error))

    def open_file_manager(self):
        try:
            shell.open_file_manager(self.active.real_folder)
        except shell.LaunchError as error:
            self.warn(str(error))


def _first_name(plan) -> str:
    """The name, in the folder unpacked into, of the first thing that came out there."""
    paths = [f.to for f in plan.plan.files] + list(plan.plan.folders)
    rest = os.path.relpath(paths[0], plan.folder)
    return rest.split("/", 1)[0]


def _message(error) -> str:
    if isinstance(error, OSError) and error.strerror:
        return error.strerror + (f": {error.filename}" if error.filename else "")
    return str(error)
