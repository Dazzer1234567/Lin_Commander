"""Ported from DAZ Commander's plain text tests."""

import unittest

from lin_commander.models.plain_text import clean, is_clean


class PlainTextTests(unittest.TestCase):
    def test_flattens_typography(self):
        self.assertEqual(clean("‘hi’"), "'hi'")
        self.assertEqual(clean("“hi”"), '"hi"')
        self.assertEqual(clean("a—b–c"), "a-b-c")
        self.assertEqual(clean("wait…"), "wait...")
        self.assertEqual(clean("a b"), "a b")
        self.assertEqual(clean("• item"), "* item")
        self.assertEqual(clean("€5"), "EUR5")
        self.assertEqual(clean("a​b﻿c"), "abc")
        self.assertEqual(clean("™ → ← ½"), "(TM) -> <- 1/2")
        self.assertEqual(clean("a b　c"), "a b c")
        self.assertEqual(clean("soft­hyphen"), "softhyphen")

    def test_keeps_what_latin1_allows(self):
        self.assertEqual(clean("café naïve Zürich"), "café naïve Zürich")
        self.assertEqual(clean("£10 ± 5° © bidra"), "£10 ± 5° © bidra")
        self.assertEqual(clean("Hello, world! 123"), "Hello, world! 123")
        self.assertTrue(is_clean("Hello, world!"))
        self.assertFalse(is_clean("“hi”"))
        self.assertFalse(is_clean(None))

    def test_drops_what_it_cannot_represent(self):
        self.assertEqual(clean("ab中文cd"), "abcd")
        self.assertEqual(clean("hi \U0001F600 there"), "hi  there")
        self.assertEqual(clean("Āā"), "Aa")
        self.assertEqual(clean("Škoda"), "Skoda")

    def test_normalises_lines_and_controls(self):
        self.assertEqual(clean("a\r\nb\rc"), "a\nb\nc")
        self.assertEqual(clean("a\tb"), "a\tb")
        self.assertEqual(clean("a\x01b\x07c\x85"), "abc")
        self.assertEqual(clean(None), "")
        self.assertEqual(clean(""), "")


if __name__ == "__main__":
    unittest.main()
