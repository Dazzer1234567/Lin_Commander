"""Ported from DAZ Commander's tests: listing, ordering, status line, landing."""

import os
import tempfile
import unittest

from lin_commander.models.file_item import FileItem, SortColumn
from lin_commander.models.lister import (
    default_parent,
    format_bytes,
    landing,
    list_directory,
    natural_compare,
    same_folder,
    sort_items,
    summarize,
)


def write(path, text=""):
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


class ListingTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = self._tmp.name

    def tearDown(self):
        self._tmp.cleanup()

    def test_listing_includes_parent_and_entries(self):
        write(os.path.join(self.dir, "a.txt"), "a")
        write(os.path.join(self.dir, "b.txt"), "bb")
        os.mkdir(os.path.join(self.dir, "sub"))

        items = list_directory(self.dir, show_hidden=False)

        self.assertEqual(sum(1 for i in items if i.is_parent), 1)
        self.assertTrue(items[0].is_parent)
        self.assertEqual(items[0].full_path, os.path.dirname(self.dir))
        self.assertEqual(sum(1 for i in items if not i.is_parent), 3)
        self.assertEqual(next(i for i in items if i.file_name == "b.txt").size, 2)
        sub = next(i for i in items if i.file_name == "sub")
        self.assertTrue(sub.is_directory)
        self.assertEqual(sub.size, 0)
        self.assertGreater(sub.modified, 0)

    def test_parent_of_decides_the_parent_entry(self):
        write(os.path.join(self.dir, "a.txt"))
        items = list_directory(self.dir, False, parent_of=lambda p: None)
        self.assertFalse(any(i.is_parent for i in items))
        items = list_directory(self.dir, False, parent_of=lambda p: "/elsewhere")
        self.assertEqual(items[0].full_path, "/elsewhere")

    def test_default_parent(self):
        self.assertIsNone(default_parent("/"))
        self.assertEqual(default_parent("/home"), "/")
        self.assertEqual(default_parent("/home/darius/"), "/home")

    def test_hidden_files_are_filtered_unless_requested(self):
        write(os.path.join(self.dir, "visible.txt"), "v")
        write(os.path.join(self.dir, ".secret.txt"), "s")

        without = list_directory(self.dir, show_hidden=False)
        with_ = list_directory(self.dir, show_hidden=True)

        self.assertTrue(all(i.file_name != ".secret.txt" for i in without))
        secret = next(i for i in with_ if i.file_name == ".secret.txt")
        self.assertIn("h", secret.attr_text)

    def test_attributes_follow_linux_meanings(self):
        script = os.path.join(self.dir, "run.sh")
        write(script, "#!/bin/sh\n")
        os.chmod(script, 0o755)
        target = os.path.join(self.dir, "real")
        os.mkdir(target)
        os.symlink(target, os.path.join(self.dir, "link"))
        os.symlink(os.path.join(self.dir, "missing"), os.path.join(self.dir, "broken"))

        items = {i.file_name: i for i in list_directory(self.dir, False)}
        self.assertIn("x", items["run.sh"].attr_text)
        self.assertTrue(items["link"].is_directory)
        self.assertIn("l", items["link"].attr_text)
        self.assertFalse(items["broken"].is_directory)
        self.assertEqual(items["broken"].size, 0)
        self.assertIn("l", items["broken"].attr_text)

    def test_sort_puts_parent_then_directories_then_files(self):
        write(os.path.join(self.dir, "aaa.txt"))
        os.mkdir(os.path.join(self.dir, "zzz"))

        items = list_directory(self.dir, show_hidden=False)
        sort_items(items, SortColumn.NAME, descending=False)
        self.assertTrue(items[0].is_parent)
        self.assertEqual(items[1].file_name, "zzz")
        self.assertEqual(items[2].file_name, "aaa.txt")

        # Descending must not dislodge the parent or the directory grouping.
        sort_items(items, SortColumn.NAME, descending=True)
        self.assertTrue(items[0].is_parent)
        self.assertEqual(items[1].file_name, "zzz")

    def test_sort_uses_natural_number_order(self):
        for name in ("file10.txt", "file9.txt", "file1.txt"):
            write(os.path.join(self.dir, name))
        items = list_directory(self.dir, show_hidden=False)
        sort_items(items, SortColumn.NAME, descending=False)
        order = [i.file_name for i in items if not i.is_parent]
        self.assertEqual(order, ["file1.txt", "file9.txt", "file10.txt"])

    def test_name_and_extension_are_split_for_files_only(self):
        write(os.path.join(self.dir, "report.tar.gz"))
        write(os.path.join(self.dir, "Makefile"))
        write(os.path.join(self.dir, ".gitignore"))
        os.mkdir(os.path.join(self.dir, "my.folder"))

        items = {i.file_name: i for i in list_directory(self.dir, show_hidden=True)}
        pairs = {n: (i.display_name, i.extension) for n, i in items.items()}
        self.assertEqual(pairs["report.tar.gz"], ("report.tar", "gz"))
        self.assertEqual(pairs["Makefile"], ("Makefile", ""))
        self.assertEqual(pairs[".gitignore"], (".gitignore", ""))
        self.assertEqual(pairs["my.folder"], ("my.folder", ""))


def item(name, is_dir=False, size=0, modified=0.0):
    return FileItem(full_path="/x/" + name, file_name=name, is_directory=is_dir,
                    size=size, modified=modified)


class OrderingTests(unittest.TestCase):
    def test_natural_compare(self):
        self.assertLess(natural_compare("file9", "file10"), 0)
        self.assertGreater(natural_compare("file10", "file9"), 0)
        self.assertEqual(natural_compare("ABC", "abc"), 0)
        self.assertLess(natural_compare("a", "B"), 0)
        self.assertLess(natural_compare("a", "ab"), 0)
        self.assertLess(natural_compare("x2y", "x10a"), 0)

    def test_size_sort_breaks_ties_by_name_and_descending_flips_both(self):
        items = [item("b", size=5), item("a", size=5), item("c", size=1), item("..")]
        items[3].is_parent = True
        items[3].is_directory = True
        sort_items(items, SortColumn.SIZE, descending=False)
        self.assertEqual([i.file_name for i in items], ["..", "c", "a", "b"])
        sort_items(items, SortColumn.SIZE, descending=True)
        self.assertEqual([i.file_name for i in items], ["..", "b", "a", "c"])

    def test_date_and_extension_columns(self):
        items = [item("x.b", modified=2), item("y.a", modified=1), item("d", is_dir=True)]
        sort_items(items, SortColumn.DATE, descending=False)
        self.assertEqual([i.file_name for i in items], ["d", "y.a", "x.b"])
        sort_items(items, SortColumn.EXTENSION, descending=True)
        self.assertEqual([i.file_name for i in items], ["d", "x.b", "y.a"])


class TextTests(unittest.TestCase):
    def test_format_bytes_is_human_readable(self):
        self.assertEqual(format_bytes(512), "512 B")
        self.assertTrue(format_bytes(2048).startswith("2"))
        self.assertEqual(format_bytes(5 * 1024 * 1024), "5 M")
        self.assertEqual(format_bytes(1023), "1,023 B")
        self.assertEqual(format_bytes(1536), "1.5 K")
        self.assertEqual(format_bytes(1048576), "1 M")
        self.assertEqual(format_bytes(0), "0 B")

    def test_status_line_shows_folder_and_selection(self):
        idle = summarize(3, 20, 192_512, 0, 0, 0)
        self.assertEqual(idle, "3 files, 20 dirs  —  188 K")

        marked = summarize(3, 20, 192_512, 2, 0, 65_536)
        self.assertTrue(marked.startswith("3 files, 20 dirs  —  188 K"), marked)
        self.assertTrue(marked.endswith("selected 2 files  —  64 K"), marked)
        self.assertEqual(marked, "3 files, 20 dirs  —  188 K   ·   selected 2 files  —  64 K")

        dirs = summarize(3, 20, 192_512, 0, 2, 0)
        self.assertTrue(dirs.endswith("selected 2 dirs  —  0 B"), dirs)

        both = summarize(3, 20, 192_512, 1, 1, 1024)
        self.assertTrue(both.endswith("selected 1 file + 1 dir  —  1 K"), both)

        self.assertEqual(summarize(1, 1, 0, 0, 0, 0), "1 file, 1 dir  —  0 B")
        self.assertEqual(summarize(1234, 0, 0, 0, 0, 0), "1,234 files, 0 dirs  —  0 B")

    def test_copy_landing_is_worked_out_from_what_was_typed(self):
        self.assertEqual(landing("/backup", "song.wav", single=True, target_is_folder=True),
                         ("/backup", "song.wav"))
        self.assertEqual(landing("/backup/take 2.wav", "song.wav", single=True,
                                 target_is_folder=False),
                         ("/backup", "take 2.wav"))
        self.assertEqual(landing("/new", "song.wav", single=False, target_is_folder=False),
                         ("/new", "song.wav"))
        self.assertIsNone(landing("   ", "song.wav", single=True, target_is_folder=False))
        self.assertIsNone(landing("song.wav", "song.wav", single=True, target_is_folder=False))

    def test_folder_paths_compare_loosely(self):
        self.assertTrue(same_folder("/home/work/", "/home/work"))
        self.assertTrue(same_folder("  /home/work ", "/home/work"))
        self.assertFalse(same_folder("/home/Work", "/home/work"))  # Linux is case-sensitive
        self.assertFalse(same_folder("/home/work", "/home/works"))
        self.assertTrue(same_folder("/", "/"))
        self.assertTrue(same_folder("/", "//"))
        self.assertFalse(same_folder("/", ""))


if __name__ == "__main__":
    unittest.main()
