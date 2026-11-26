"""Ported from DAZ Commander's Find Files tests."""

import os
import sys
import tempfile
import threading
import time
import unittest

from lin_commander.models.file_search import (
    FileMask,
    SearchCriteria,
    SizeComparison,
    TextMatcher,
    date_matches,
    run,
    size_matches,
)


def write(path, text="", encoding="utf-8"):
    with open(path, "w", encoding=encoding, newline="") as f:
        f.write(text)


class MaskTests(unittest.TestCase):
    def test_search_masks_follow_total_commander(self):
        either = FileMask("*.cs;*.xaml")
        self.assertTrue(either.matches("App.cs") and either.matches("App.xaml"))
        self.assertFalse(either.matches("App.txt"))

        self.assertTrue(FileMask("*.cs *.xaml").matches("App.xaml"))
        self.assertTrue(FileMask("*.cs,*.xaml").matches("App.xaml"))

        word = FileMask("report")
        self.assertTrue(word.matches("Q3 report final.doc"))
        self.assertFalse(word.matches("summary.doc"))

        excluding = FileMask("*.* | *.bak;*.tmp")
        self.assertTrue(excluding.matches("notes.txt"))
        self.assertFalse(excluding.matches("notes.bak"))

        everything = FileMask("*.*")
        self.assertTrue(everything.matches_everything)
        self.assertTrue(everything.matches("README") and everything.matches("a.txt"))

        blank = FileMask("")
        self.assertTrue(blank.matches_everything and blank.matches("anything"))

        single = FileMask("?.txt")
        self.assertTrue(single.matches("a.txt"))
        self.assertFalse(single.matches("ab.txt"))

        self.assertTrue(FileMask("*.CS").matches("app.cs"))
        self.assertFalse(FileMask("*.CS", case_sensitive=True).matches("app.cs"))
        self.assertTrue(FileMask("a+b(1).txt").matches("a+b(1).txt"))


class FilterTests(unittest.TestCase):
    def test_search_filters_on_size_and_date(self):
        at_least = SearchCriteria(size_rule=SizeComparison.AT_LEAST, size_bytes=1000)
        self.assertTrue(size_matches(at_least, 1000))
        self.assertFalse(size_matches(at_least, 999))

        at_most = SearchCriteria(size_rule=SizeComparison.AT_MOST, size_bytes=1000)
        self.assertTrue(size_matches(at_most, 10))
        self.assertFalse(size_matches(at_most, 1001))

        exactly = SearchCriteria(size_rule=SizeComparison.EXACTLY, size_bytes=7)
        self.assertTrue(size_matches(exactly, 7))
        self.assertFalse(size_matches(exactly, 8))

        self.assertTrue(size_matches(SearchCriteria(), sys.maxsize))

        def stamp(*parts):
            return time.mktime(tuple(parts) + (0,) * (6 - len(parts)) + (0, 0, -1))

        window = SearchCriteria(modified_after=stamp(2026, 1, 1),
                                modified_before=stamp(2026, 12, 31, 23, 59, 59))
        self.assertTrue(date_matches(window, stamp(2026, 6, 1)))
        self.assertFalse(date_matches(window, stamp(2025, 12, 31)))
        self.assertFalse(date_matches(window, stamp(2027, 1, 1)))
        self.assertTrue(date_matches(SearchCriteria(), 0))

    def test_roots_split_on_semicolons(self):
        self.assertEqual(SearchCriteria(where=" /a ; ;/b c;").roots, ["/a", "/b c"])
        self.assertEqual(SearchCriteria().roots, [])


class TextTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = self._tmp.name
        self.file = os.path.join(self.dir, "notes.txt")
        write(self.file, "alpha beta\nthe Gamma ray\n")

    def tearDown(self):
        self._tmp.cleanup()

    def accepts(self, path=None, **kw):
        return TextMatcher(SearchCriteria(**kw)).accepts(path or self.file)

    def test_search_finds_text_inside_files(self):
        self.assertTrue(self.accepts(text="beta"))
        self.assertTrue(self.accepts(text="GAMMA"))
        self.assertFalse(self.accepts(text="GAMMA", case_sensitive=True))
        self.assertTrue(self.accepts(text="amm"))
        self.assertFalse(self.accepts(text="amm", whole_words=True))
        self.assertTrue(self.accepts(text="gamma", whole_words=True))
        self.assertTrue(self.accepts(text="b[aeiou]ta", use_regex=True))
        self.assertTrue(self.accepts(text="delta", not_containing=True))
        self.assertFalse(self.accepts(text="beta", not_containing=True))
        self.assertTrue(self.accepts())
        self.assertFalse(self.accepts(os.path.join(self.dir, "gone.txt"), text="beta"))
        self.assertFalse(self.accepts(os.path.join(self.dir, "gone.txt"), text="beta",
                                      not_containing=True))

    def test_whole_words_beside_punctuation(self):
        write(self.file, "call foo() now")
        self.assertTrue(self.accepts(text="foo()", whole_words=True))

    def test_a_half_typed_regex_is_not_wanted(self):
        matcher = TextMatcher(SearchCriteria(text="([", use_regex=True))
        self.assertFalse(matcher.wanted)
        self.assertTrue(matcher.accepts(self.file))
        self.assertTrue(TextMatcher(SearchCriteria(text="x")).wanted)
        self.assertFalse(TextMatcher(SearchCriteria()).wanted)

    def test_lines_are_matched_one_at_a_time(self):
        write(self.file, "first\r\nsecond\rthird\n")
        self.assertTrue(self.accepts(text="^second$", use_regex=True))
        self.assertFalse(self.accepts(text="first.second", use_regex=True))

    def test_encodings_are_detected_from_the_bom(self):
        for encoding in ("utf-8-sig", "utf-16", "utf-16-be"):
            path = os.path.join(self.dir, encoding + ".txt")
            if encoding == "utf-16-be":
                with open(path, "wb") as f:
                    f.write(b"\xfe\xff" + "naïve Zürich".encode("utf-16-be"))
            else:
                write(path, "naïve Zürich", encoding=encoding)
            self.assertTrue(self.accepts(path, text="zürich"), encoding)
            self.assertTrue(self.accepts(path, text="^naïve", use_regex=True), encoding)

    def test_a_directory_is_not_read(self):
        self.assertFalse(self.accepts(self.dir, text="x"))


class WalkTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = self._tmp.name
        self.deep = os.path.join(self.dir, "inner")
        os.mkdir(self.deep)
        write(os.path.join(self.dir, "top.txt"), "hello")
        write(os.path.join(self.dir, "top.log"), "hello")
        write(os.path.join(self.deep, "buried.txt"), "hello")

    def tearDown(self):
        self._tmp.cleanup()

    def find(self, criteria, cancel=None, scanning=None):
        hits = []
        run(criteria, hits.append, cancel or threading.Event(), scanning)
        return hits

    def test_search_walks_folders_and_reports_matches(self):
        scanned = []
        found = self.find(SearchCriteria(masks="*.txt", where=self.dir), scanning=scanned.append)
        self.assertEqual(sorted(i.file_name for i in found), ["buried.txt", "top.txt"])
        self.assertEqual(sorted(scanned), sorted([self.dir, self.deep]))

        shallow = self.find(SearchCriteria(masks="*.txt", where=self.dir, recursive=False))
        self.assertEqual(len(shallow), 1)

        cancelled = threading.Event()
        cancelled.set()
        self.assertEqual(self.find(SearchCriteria(masks="*.*", where=self.dir), cancelled), [])

        missing = self.find(SearchCriteria(masks="*.*", where=os.path.join(self.dir, "nowhere")))
        self.assertEqual(missing, [])

    def test_hits_carry_their_details(self):
        hit = self.find(SearchCriteria(masks="top.log", where=self.dir))[0]
        self.assertEqual(hit.full_path, os.path.join(self.dir, "top.log"))
        self.assertEqual((hit.display_name, hit.extension), ("top", "log"))
        self.assertEqual(hit.size, 5)
        self.assertFalse(hit.is_directory)
        self.assertGreater(hit.modified, 0)

    def test_text_size_and_several_roots_combine(self):
        other = tempfile.TemporaryDirectory()
        self.addCleanup(other.cleanup)
        write(os.path.join(other.name, "far.txt"), "goodbye")
        found = self.find(SearchCriteria(masks="*.txt", where=f"{self.dir};{other.name}",
                                         text="bye"))
        self.assertEqual([i.file_name for i in found], ["far.txt"])
        found = self.find(SearchCriteria(where=f"{self.dir};{other.name}",
                                         size_rule=SizeComparison.AT_LEAST, size_bytes=6))
        self.assertEqual([i.file_name for i in found], ["far.txt"])

    def test_hidden_entries_are_skipped_unless_asked_for(self):
        secret = os.path.join(self.dir, ".secret")
        os.mkdir(secret)
        write(os.path.join(secret, "inside.txt"))
        write(os.path.join(self.dir, ".dot.txt"))

        names = sorted(i.file_name for i in self.find(SearchCriteria(masks="*.txt", where=self.dir)))
        self.assertEqual(names, ["buried.txt", "top.txt"])

        names = sorted(i.file_name for i in self.find(
            SearchCriteria(masks="*.txt", where=self.dir, include_hidden=True)))
        self.assertEqual(names, [".dot.txt", "buried.txt", "inside.txt", "top.txt"])

    def test_symlinked_folders_are_not_followed(self):
        os.symlink(self.dir, os.path.join(self.deep, "loop"))
        found = self.find(SearchCriteria(masks="*.txt", where=self.dir))
        self.assertEqual(len(found), 2)

    def test_cancelling_midway_stops_the_walk(self):
        cancel = threading.Event()
        hits = []

        def found(item):
            hits.append(item)
            cancel.set()

        run(SearchCriteria(where=self.dir), found, cancel)
        self.assertEqual(len(hits), 1)


if __name__ == "__main__":
    unittest.main()
