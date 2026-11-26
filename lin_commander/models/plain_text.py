"""Reduces text to what ISO 8859-1 can hold.

Ported from DAZ Commander's Services/PlainText.cs. Pasting from a browser or a
word processor drags in curly quotes, long dashes, non-breaking spaces and
invisible marks; this turns them into their plain equivalents so what comes
back out is ordinary text.
"""

from __future__ import annotations

import unicodedata

# The highest code point ISO 8859-1 can represent.
_LATIN1_MAX = 0xFF

# Characters with an obvious plain spelling. Accented Latin letters are
# deliberately absent: they fit in ISO 8859-1 and should survive untouched.
_EQUIVALENTS: dict[str, str] = {
    # quotes
    "‘": "'", "’": "'", "‚": "'", "‛": "'",
    "′": "'", "ʼ": "'",
    "“": '"', "”": '"', "„": '"', "‟": '"',
    "″": '"',
    # dashes and minus signs
    "‐": "-", "‑": "-", "‒": "-", "–": "-",
    "—": "-", "―": "-", "−": "-",
    # spaces that are not a plain space
    " ": " ", " ": " ", " ": " ", "　": " ",
    **{chr(c): " " for c in range(0x2000, 0x200B)},
    # marks that carry no meaning once the formatting is gone
    "​": "", "‌": "", "‍": "", "﻿": "", "­": "",
    # symbols a page is likely to contain
    "…": "...",
    "•": "*", "●": "*", "▪": "*", "⁃": "-",
    "™": "(TM)",
    "€": "EUR",  # not in ISO 8859-1, despite appearances
    "→": "->", "←": "<-",
    "¼": "1/4", "½": "1/2", "¾": "3/4",
}


def clean(text: str | None) -> str:
    """Plain equivalents for typographic characters, accents kept where
    ISO 8859-1 allows them, anything else dropped, line endings normalised to
    "\\n" and tabs kept."""
    if not text:
        return ""

    out: list[str] = []
    for ch in text.replace("\r\n", "\n").replace("\r", "\n"):
        if ch == "\n" or ch == "\t":
            out.append(ch)
            continue

        # other control characters carry formatting, not text
        if unicodedata.category(ch) == "Cc":
            continue

        plain = _EQUIVALENTS.get(ch)
        if plain is not None:
            out.append(plain)
            continue

        code = ord(ch)
        if code <= _LATIN1_MAX:
            out.append(ch)
            continue

        # Above U+FFFF (emoji and the like) there is nothing to fold to; lone
        # surrogates, which C# also drops, likewise.
        if code > 0xFFFF or 0xD800 <= code <= 0xDFFF:
            continue

        out.append(_fold(ch))

    return "".join(out)


def _fold(ch: str) -> str:
    """Last resort for a character ISO 8859-1 cannot hold: strip its accents and
    keep the base letter if that fits. Anything with no Latin form at all (CJK,
    say) is dropped rather than replaced with question marks."""
    return "".join(
        part
        for part in unicodedata.normalize("NFD", ch)
        if unicodedata.category(part) != "Mn" and ord(part) <= _LATIN1_MAX
    )


def is_clean(text: str | None) -> bool:
    """True when the text is already what clean() would produce."""
    return text is not None and clean(text) == text
