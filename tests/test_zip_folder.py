"""Ported from DAZ Commander's tests: ZipPathsAreToldFromFolders .. ZipFileIsPutOutForOpening."""

from __future__ import annotations

import os
import shutil
import tempfile
import time
import unittest
import zipfile

from lin_commander.models import zip_folder
from lin_commander.models.file_item import Attr
from lin_commander.models.progress import FileOpProgress
from lin_commander.models.zip_folder import ZipLocation

STAMP = (2024, 3, 5, 14, 30, 0)


def make_zip(folder: str, name: str, *entries: tuple[str, str]) -> str:
    """Writes a zip file. A name ending in a slash is a folder with an entry of its own;
    the folders files sit in get none, which is how most archives are written."""
    path = os.path.join(folder, name)
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
        for entry, text in entries:
            zf.writestr(zipfile.ZipInfo(entry, STAMP), b"" if entry.endswith("/") else text.encode())
    return path


def sample_zip(folder: str) -> str:
    return make_zip(folder, "pack.zip",
                    ("readme.txt", "read me"),
                    ("docs/guide.txt", "the guide"),
                    ("docs/img/logo.png", "not really a picture"),
                    ("docs/img/deep/note.txt", "deep"),
                    ("empty/", ""))


def read(path: str) -> str:
    with open(path, encoding="utf-8") as f:
        return f.read()


def write(path: str, text: str) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


class ProgressSpy(FileOpProgress):
    def __init__(self, cancel: bool = False):
        self.was_started = False
        self.was_finished = False
        self.completed = 0
        self.fraction = 0.0
        self.went_backwards = False
        self.items: list[str] = []
        self.cancel = cancel

    def started(self):
        self.was_started = True

    def finished(self):
        self.was_finished = True

    def item_started(self, name):
        self.items.append(name)

    def item_finished(self):
        self.completed += 1

    def advanced(self, fraction):
        if fraction < self.fraction:
            self.went_backwards = True
        self.fraction = fraction

    @property
    def cancel_requested(self):
        return self.cancel


class _RawNameInfo(zipfile.ZipInfo):
    """Writes the name in a chosen encoding and does not flag it as UTF-8, the way older
    programs did."""

    encoding = "cp437"

    def _encodeFilenameFlags(self):
        return self.filename.encode(self.encoding), self.flag_bits & ~0x800


class TempCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = os.path.realpath(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def fresh(self, name: str) -> str:
        path = os.path.join(self.root, name)
        os.makedirs(path, exist_ok=True)
        return path


class ZipPathsAreToldFromFolders(TempCase):
    def test_paths(self):
        d = self.fresh("zip_paths")
        z = sample_zip(d)

        top = zip_folder.locate(z)
        self.assertEqual(top, ZipLocation(z, ""), "a zip file is a place to go")

        inner = zip_folder.locate(z + "/docs/img")
        self.assertEqual(inner, ZipLocation(z, "docs/img"), "so is a folder inside it")
        self.assertEqual(inner.path, z + "/docs/img", "the path shown runs on from the zip file")
        self.assertEqual(inner.folder, d, "the real folder is the one the zip file is in")
        self.assertEqual(zip_folder.locate(z + "/docs/").inside, "docs", "a closing slash makes no difference")

        upper = make_zip(d, "UPPER.ZIP", ("docs/a.txt", "a"))
        self.assertEqual(zip_folder.locate(upper + "/docs").inside, "docs", "nor does the case of the extension")
        # Linux names are case-sensitive: PACK.ZIP is not pack.zip
        self.assertIsNone(zip_folder.locate(os.path.join(d, "PACK.ZIP") + "/docs"))

        # a folder can be called anything, .zip included
        lookalike = os.path.join(d, "folder.zip")
        write(os.path.join(lookalike, "a.txt"), "a")
        self.assertIsNone(zip_folder.locate(lookalike), "a folder named like a zip file is a folder")
        self.assertIsNone(zip_folder.locate(os.path.join(lookalike, "sub")), "and so is what is in it")

        nested = zip_folder.locate(make_zip(lookalike, "in.zip", ("x.txt", "x")) + "/sub")
        self.assertIsNotNone(nested, "a zip file inside such a folder is still found")
        self.assertEqual(nested.inside, "sub")
        self.assertTrue(nested.archive.endswith("folder.zip/in.zip"))

        self.assertIsNone(zip_folder.locate(os.path.join(d, "gone.zip")), "a zip file that is not there is nowhere")
        self.assertIsNone(zip_folder.locate(os.path.join(d, "pack.zipped")), ".zip has to be the whole extension")
        self.assertIsNone(zip_folder.locate(d), "an ordinary folder is not an archive")
        self.assertIsNone(zip_folder.locate(None))
        self.assertIsNone(zip_folder.locate("  "))
        self.assertIsNone(zip_folder.locate("/"))

        self.assertTrue(zip_folder.is_zip("/a/B.ZIP"))
        self.assertFalse(zip_folder.is_zip("/a/b.7z"))
        self.assertFalse(zip_folder.is_zip("/a/zip"))

    def test_top_of_root_archive_folder(self):
        self.assertEqual(ZipLocation("/x.zip", "").folder, "/")
        self.assertEqual(ZipLocation("/x.zip", "a/b").path, "/x.zip/a/b")


class ZipIsListedLikeAFolder(TempCase):
    def names(self, items):
        return sorted(i.file_name for i in items if not i.is_parent)

    def test_listing(self):
        d = self.fresh("zip_list")
        z = sample_zip(d)

        top = zip_folder.list_folder(zip_folder.locate(z), show_hidden=False)
        self.assertEqual(self.names(top), ["docs", "empty", "readme.txt"])
        by = {i.file_name: i for i in top}
        self.assertTrue(by["docs"].is_directory, "a folder with no entry of its own is still listed")
        self.assertTrue(by["empty"].is_directory, "an empty folder is listed too")
        self.assertTrue(by["docs"].attributes & Attr.DIRECTORY)
        self.assertNotIn("guide.txt", by)
        self.assertNotIn("img", by)

        up = [i for i in top if i.is_parent]
        self.assertEqual(len(up), 1)
        self.assertIs(top[0], up[0], "'..' comes first")
        self.assertEqual(up[0].full_path, d, "up from the top is the folder the zip file is in")

        readme = by["readme.txt"]
        self.assertEqual(readme.size, len("read me"))
        self.assertEqual((readme.display_name, readme.extension), ("readme", "txt"))
        t = time.localtime(readme.modified)
        self.assertEqual((t.tm_year, t.tm_mon, t.tm_mday, t.tm_hour, t.tm_min), (2024, 3, 5, 14, 30))
        self.assertEqual(readme.full_path, z + "/readme.txt")

        docs = zip_folder.list_folder(zip_folder.locate(z + "/docs"), show_hidden=False)
        self.assertEqual(self.names(docs), ["guide.txt", "img"], "a folder inside lists only what is in it")
        self.assertEqual([i.full_path for i in docs if i.is_parent], [z], "up from there is the top")
        self.assertEqual(next(i for i in docs if i.file_name == "img").full_path, z + "/docs/img")

        empty = zip_folder.list_folder(zip_folder.locate(z + "/empty"), show_hidden=False)
        self.assertEqual(len(empty), 1)
        self.assertTrue(empty[0].is_parent, "an empty folder can be gone into")

        with self.assertRaises(FileNotFoundError):
            zip_folder.list_folder(zip_folder.locate(z + "/nowhere"), show_hidden=False)

        broken = os.path.join(d, "broken.zip")
        write(broken, "this is not a zip file")
        with self.assertRaises(Exception):
            zip_folder.list_folder(zip_folder.locate(broken), show_hidden=False)

        # the listing is kept between visits, so a changed archive has to be noticed
        os.remove(z)
        make_zip(d, "pack.zip", ("new.txt", "a different archive, and a different size"))
        again = self.names(zip_folder.list_folder(zip_folder.locate(z), show_hidden=False))
        self.assertIn("new.txt", again)
        self.assertNotIn("readme.txt", again)

    def test_missing_folder_entries_and_case(self):
        d = self.fresh("zip_case")
        z = make_zip(d, "c.zip", ("a/deep/x.txt", "x"), ("A/y.txt", "y"))
        names = self.names(zip_folder.list_folder(zip_folder.locate(z), show_hidden=False))
        self.assertEqual(names, ["A", "a"], "folders differing only in case are two folders")
        inner = self.names(zip_folder.list_folder(zip_folder.locate(z + "/a"), show_hidden=False))
        self.assertEqual(inner, ["deep"])

    def test_hidden(self):
        d = self.fresh("zip_hidden")
        z = os.path.join(d, "h.zip")
        with zipfile.ZipFile(z, "w") as zf:
            zf.writestr(zipfile.ZipInfo(".dot", STAMP), b"x")
            zf.writestr(zipfile.ZipInfo(".git/config", STAMP), b"x")
            info = zipfile.ZipInfo("dos_hidden.txt", STAMP)
            info.create_system = 0
            info.external_attr = 0x02 | 0x20
            zf.writestr(info, b"x")
            info = zipfile.ZipInfo("ro.txt", STAMP)
            info.create_system = 0
            info.external_attr = 0x01
            zf.writestr(info, b"x")
            # a Unix-made entry: its low byte is not DOS attributes
            info = zipfile.ZipInfo("unix.txt", STAMP)
            info.create_system = 3
            info.external_attr = (0o100644 << 16) | 0x02
            zf.writestr(info, b"x")
            zf.writestr(zipfile.ZipInfo("plain.txt", STAMP), b"x")

        at = zip_folder.locate(z)
        shown = self.names(zip_folder.list_folder(at, show_hidden=False))
        self.assertEqual(shown, ["plain.txt", "ro.txt", "unix.txt"])
        everything = {i.file_name: i for i in zip_folder.list_folder(at, show_hidden=True)}
        self.assertEqual(sorted(n for n in everything if n != ".."),
                         [".dot", ".git", "dos_hidden.txt", "plain.txt", "ro.txt", "unix.txt"])
        self.assertEqual(everything["dos_hidden.txt"].attributes, Attr.HIDDEN | Attr.ARCHIVE)
        self.assertEqual(everything["ro.txt"].attributes, Attr.READONLY)
        self.assertEqual(everything["unix.txt"].attributes, Attr.NONE)


class ZipIsCopiedOut(TempCase):
    def test_copy(self):
        z = sample_zip(self.fresh("zip_copy"))
        top = zip_folder.locate(z)

        into = self.fresh("zip_copy_into")
        spy = ProgressSpy()
        plan = zip_folder.plan(top, ["docs", "readme.txt", "empty"], into)
        outcome = zip_folder.extract(plan, overwrite=True, progress=spy)

        self.assertEqual((outcome.copied, outcome.skipped, outcome.cancelled, outcome.failures), (4, 0, False, []))
        self.assertEqual(read(os.path.join(into, "readme.txt")), "read me")
        self.assertEqual(read(os.path.join(into, "docs", "img", "deep", "note.txt")), "deep")
        self.assertTrue(os.path.isfile(os.path.join(into, "docs", "guide.txt")))
        self.assertTrue(os.path.isdir(os.path.join(into, "empty")))
        self.assertEqual(time.localtime(os.path.getmtime(os.path.join(into, "readme.txt"))).tm_year, 2024,
                         "files keep the date they had in the archive")
        self.assertEqual(len(os.listdir(into)), 3, "nothing else comes along")

        self.assertTrue(spy.was_started and spy.was_finished)
        self.assertEqual(spy.completed, 4)
        self.assertAlmostEqual(spy.fraction, 1, places=3)
        self.assertFalse(spy.went_backwards)

        inner = self.fresh("zip_copy_inner")
        zip_folder.extract(zip_folder.plan(zip_folder.locate(z + "/docs"), ["img"], inner), overwrite=True)
        self.assertTrue(os.path.isfile(os.path.join(inner, "img", "logo.png")))
        self.assertFalse(os.path.exists(os.path.join(inner, "docs")),
                         "copying from inside a folder leaves the folders above it behind")

        renamed = os.path.join(self.fresh("zip_copy_rename"), "other.txt")
        zip_folder.extract(zip_folder.plan(top, ["readme.txt"], renamed), overwrite=True)
        self.assertEqual(read(renamed), "read me", "one file can be copied under another name")

        renamed_folder = os.path.join(self.fresh("zip_copy_rename_dir"), "manual")
        zip_folder.extract(zip_folder.plan(top, ["docs"], renamed_folder), overwrite=True)
        self.assertTrue(os.path.isfile(os.path.join(renamed_folder, "guide.txt")))
        self.assertFalse(os.path.exists(os.path.join(renamed_folder, "docs")))

        made = os.path.join(self.fresh("zip_copy_new"), "fresh")
        zip_folder.extract(zip_folder.plan(top, ["docs", "readme.txt"], made + "/"), overwrite=True)
        self.assertTrue(os.path.isfile(os.path.join(made, "readme.txt")))
        self.assertTrue(os.path.isfile(os.path.join(made, "docs", "guide.txt")))

        halted = self.fresh("zip_copy_cancel")
        stop = ProgressSpy(cancel=True)
        stopped = zip_folder.extract(zip_folder.plan(top, ["docs", "readme.txt"], halted), overwrite=True,
                                     progress=stop)
        self.assertTrue(stopped.cancelled)
        self.assertEqual(stopped.copied, 0)
        self.assertFalse(os.path.exists(os.path.join(halted, "readme.txt")))
        self.assertTrue(stop.was_finished, "and still says it has finished")

    def test_cancel_mid_file_leaves_no_half_file(self):
        d = self.fresh("zip_mid")
        z = os.path.join(d, "big.zip")
        with zipfile.ZipFile(z, "w", zipfile.ZIP_DEFLATED) as zf:
            zf.writestr(zipfile.ZipInfo("big.bin", STAMP), os.urandom(512 * 1024))

        class StopAfterFirstChunk(ProgressSpy):
            def advanced(self, fraction):
                super().advanced(fraction)
                if fraction > 0:
                    self.cancel = True

        into = self.fresh("zip_mid_into")
        spy = StopAfterFirstChunk()
        outcome = zip_folder.extract(zip_folder.plan(zip_folder.locate(z), ["big.bin"], into), True, spy)
        self.assertTrue(outcome.cancelled)
        self.assertEqual(outcome.copied, 0)
        self.assertFalse(os.path.exists(os.path.join(into, "big.bin")), "half a file is removed")
        self.assertTrue(spy.was_finished)


class ZipCopyAsksBeforeOverwriting(TempCase):
    def test_clash(self):
        top = zip_folder.locate(sample_zip(self.fresh("zip_clash")))
        into = self.fresh("zip_clash_into")
        write(os.path.join(into, "readme.txt"), "mine, and newer")

        plan = zip_folder.plan(top, ["readme.txt", "docs"], into)
        self.assertEqual(plan.clashes(), [os.path.join(into, "readme.txt")])
        self.assertFalse(os.path.exists(os.path.join(into, "docs")), "working that out wrote nothing")
        self.assertEqual(plan.bytes, len("the guide") + len("not really a picture") + len("deep") + len("read me"))

        kept = zip_folder.extract(plan, overwrite=False)
        self.assertEqual(read(os.path.join(into, "readme.txt")), "mine, and newer")
        self.assertEqual((kept.copied, kept.skipped), (3, 1))
        self.assertTrue(os.path.isfile(os.path.join(into, "docs", "guide.txt")))

        replaced = zip_folder.extract(plan, overwrite=True)
        self.assertEqual(replaced.copied, 4)
        self.assertEqual(read(os.path.join(into, "readme.txt")), "read me")

        # A file that cannot be written must not cost the others. Linux has no mandatory
        # locks, so a folder standing where the file should go does the C#'s locking.
        blocked = os.path.join(into, "docs", "guide.txt")
        os.remove(blocked)
        os.mkdir(blocked)
        partly = zip_folder.extract(plan, overwrite=True)
        self.assertEqual(len(partly.failures), 1, partly.failures)
        self.assertTrue(partly.failures[0].startswith("guide.txt"))
        self.assertEqual(partly.copied, 3)
        self.assertTrue(os.path.isdir(blocked), "what was in the way is left alone")


class ZipCannotWriteOutsideItsTarget(TempCase):
    def test_hostile(self):
        d = self.fresh("zip_climb")
        into = self.fresh("zip_climb_into")

        z = make_zip(d, "hostile.zip",
                     ("../outside.txt", "should never be written"),
                     ("safe/../../outside2.txt", "nor this"),
                     ("../evil", "nor this"),
                     ("safe/ok.txt", "fine"),
                     ("back\\slash.txt", "a backslash is a separator"),
                     ("trailing. ", "kept as it is"))
        top = zip_folder.locate(z)
        listed = [i.file_name for i in zip_folder.list_folder(top, show_hidden=False) if not i.is_parent]

        self.assertFalse(any("outside" in n or "evil" in n for n in listed), listed)
        self.assertNotIn("..", listed)
        self.assertIn("back", listed, "a backslash in a stored name is a separator")
        self.assertIn("trailing. ", listed, "trailing dots and spaces are not a Linux problem")

        outcome = zip_folder.extract(zip_folder.plan(top, listed, into), overwrite=True)
        self.assertEqual(outcome.failures, [])
        self.assertEqual(read(os.path.join(into, "safe", "ok.txt")), "fine")
        self.assertEqual(read(os.path.join(into, "back", "slash.txt")), "a backslash is a separator")
        for dirpath, _, files in os.walk(self.root):
            self.assertFalse([f for f in files if f.startswith("outside") or f == "evil"], dirpath)

    def test_nul_in_name_is_replaced(self):
        self.assertEqual(zip_folder._tidy("a\0b/c"), "a_b/c")
        self.assertIsNone(zip_folder._tidy("a/../b"))
        self.assertIsNone(zip_folder._tidy("/./"))
        self.assertEqual(zip_folder._tidy("/abs//x/./y"), "abs/x/y")


class ZipNamesAreReadWhateverWroteThem(TempCase):
    def test_names(self):
        d = self.fresh("zip_names")

        # how an older Windows program writes a name: in the DOS code page, not saying so
        old = os.path.join(d, "old.zip")
        with zipfile.ZipFile(old, "w") as zf:
            zf.writestr(_RawNameInfo("café.txt", STAMP), b"x")
        with zipfile.ZipFile(old) as zf:
            self.assertFalse(zf.infolist()[0].flag_bits & 0x800, "the test archive is unflagged")
        names = [i.file_name for i in zip_folder.list_folder(zip_folder.locate(old), show_hidden=False)]
        self.assertIn("café.txt", names)

        # UTF-8 written without the flag, as many Linux tools do
        class Utf8Unflagged(_RawNameInfo):
            encoding = "utf-8"

        unflagged = os.path.join(d, "unflagged.zip")
        with zipfile.ZipFile(unflagged, "w") as zf:
            zf.writestr(Utf8Unflagged("naïve — 日本.txt", STAMP), b"x")
        names = [i.file_name for i in zip_folder.list_folder(zip_folder.locate(unflagged), show_hidden=False)]
        self.assertIn("naïve — 日本.txt", names)

        # and how a newer one does: UTF-8, flagged
        modern = make_zip(d, "new.zip", ("naïve — 日本.txt", "x"))
        names = [i.file_name for i in zip_folder.list_folder(zip_folder.locate(modern), show_hidden=False)]
        self.assertIn("naïve — 日本.txt", names)

        # and what comes out under such a name is the right file
        into = self.fresh("zip_names_into")
        outcome = zip_folder.extract(zip_folder.plan(zip_folder.locate(old), ["café.txt"], into), True)
        self.assertEqual(outcome.failures, [])
        self.assertEqual(read(os.path.join(into, "café.txt")), "x")


class ZipFileIsPutOutForOpening(TempCase):
    def test_temp(self):
        d = self.fresh("zip_open")
        z = sample_zip(d)

        copy = zip_folder.extract_to_temp(zip_folder.locate(z + "/docs"), "guide.txt")
        try:
            self.assertEqual(read(copy), "the guide")
            self.assertEqual(os.path.basename(copy), "guide.txt")
            self.assertTrue(copy.startswith(os.path.join(tempfile.gettempdir(), "lin-commander", "zip")))
            self.assertFalse(copy.startswith(d))

            again = zip_folder.extract_to_temp(zip_folder.locate(z + "/docs"), "guide.txt")
            self.assertEqual(again, copy, "asked for again, the same copy is handed back")

            other = zip_folder.extract_to_temp(
                zip_folder.locate(make_zip(self.fresh("zip_open_2"), "pack.zip", ("docs/guide.txt", "another"))
                                  + "/docs"),
                "guide.txt")
            try:
                self.assertNotEqual(other, copy, "the same name from another zip file does not land on it")
                self.assertEqual(read(other), "another")
                self.assertEqual(read(copy), "the guide")
            finally:
                shutil.rmtree(os.path.dirname(other), ignore_errors=True)
        finally:
            shutil.rmtree(os.path.dirname(copy), ignore_errors=True)

        with self.assertRaises(FileNotFoundError):
            zip_folder.extract_to_temp(zip_folder.locate(z), "nothing.txt")

    def test_stable_hash(self):
        # int32 wraparound, as the C# computed it
        h = 23
        for c in "abc":
            h = (h * 31 + ord(c))
        self.assertEqual(zip_folder._stable_hash("abc"), h)
        long = "x" * 50
        value = zip_folder._stable_hash(long)
        self.assertTrue(-(2 ** 31) <= value < 2 ** 31)
        self.assertEqual(value, zip_folder._stable_hash(long))


class ZipUnreadableEntries(TempCase):
    def test_encrypted_entry_is_reported(self):
        d = self.fresh("zip_enc")
        z = make_zip(d, "enc.zip", ("secret.txt", "s"), ("open.txt", "o"))
        # mark the first entry encrypted, in both headers
        with open(z, "r+b") as f:
            data = bytearray(f.read())
            local = data.find(b"PK\x03\x04")
            data[local + 6] |= 0x01
            central = data.find(b"PK\x01\x02")
            data[central + 8] |= 0x01
            f.seek(0)
            f.write(data)

        into = self.fresh("zip_enc_into")
        outcome = zip_folder.extract(zip_folder.plan(zip_folder.locate(z), ["secret.txt", "open.txt"], into), True)
        self.assertEqual(outcome.copied, 1)
        self.assertEqual(outcome.failures,
                         ["secret.txt: it is encrypted, damaged, or packed in a way this cannot read"])
        self.assertFalse(os.path.exists(os.path.join(into, "secret.txt")))


class ClearOldTemp(unittest.TestCase):
    def test_runs_without_failing(self):
        zip_folder.clear_old_temp()


if __name__ == "__main__":
    unittest.main()
