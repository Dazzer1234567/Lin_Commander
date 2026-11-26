"""Builds new file names from a mask, in the style of Total Commander's
multi-rename tool.

Ported from DAZ Commander's Services/RenameEngine.cs. Deliberately free of UI so
the placeholder rules can be tested directly.
"""

from __future__ import annotations

import os
import re
import time
import uuid
from dataclasses import dataclass, field, replace
from enum import Enum

_INT32_MIN, _INT32_MAX = -(2**31), 2**31 - 1


class LetterCase(Enum):
    UNCHANGED = 0
    LOWER = 1
    UPPER = 2
    FIRST_UPPER = 3
    TITLE_CASE = 4


class RenameStatus(Enum):
    OK = 0          # will be renamed
    UNCHANGED = 1   # the mask produced the name it already has
    DUPLICATE = 2   # two entries in this batch want the same name
    EXISTS = 3      # something else on disk already has that name
    INVALID = 4     # empty, or not something a file name can be


@dataclass
class RenameOptions:
    name_mask: str = "[N]"
    extension_mask: str = "[E]"
    search_for: str = ""
    replace_with: str = ""
    case_sensitive: bool = False
    use_regex: bool = False
    case: LetterCase = LetterCase.UNCHANGED
    counter_start: int = 1
    counter_step: int = 1
    counter_digits: int = 1


@dataclass(frozen=True)
class RenamePlan:
    """One row of the preview: where a file is now and what it would become."""

    full_path: str
    old_name: str
    new_name: str
    status: RenameStatus

    @property
    def will_rename(self) -> bool:
        return self.status == RenameStatus.OK


@dataclass
class RenameOutcome:
    renamed: int
    errors: list[str] = field(default_factory=list)
    undo: list[tuple[str, str]] = field(default_factory=list)  # (from, to)


_TOKEN = re.compile(r"\[([^\]]*)\]")


# ---------------------------------------------------------------- .NET path rules


def _file_name(path: str) -> str:
    """Path.GetFileName: everything after the last "/"."""
    return path[path.rfind("/") + 1 :]


def _stem_and_extension(file_name: str) -> tuple[str, str]:
    """Path.GetFileNameWithoutExtension and GetExtension (without the dot).

    .NET's rules, not os.path.splitext's: the last dot always splits, even a
    leading one, so ".bashrc" is stem "" and extension "bashrc"; a trailing dot
    ("a.") gives stem "a" and no extension.
    """
    dot = file_name.rfind(".")
    if dot < 0:
        return file_name, ""
    return file_name[:dot], file_name[dot + 1 :]


def _directory_name(path: str) -> str | None:
    """Path.GetDirectoryName on Unix: None for the root (or nothing), "" for a
    bare name."""
    if not path or path.strip("/") == "":
        return None
    cut = path.rfind("/")
    if cut < 0:
        return ""
    head = path[:cut].rstrip("/")
    return head if head else "/"


def _try_int(text: str) -> int | None:
    """int.TryParse: optional surrounding whitespace and sign, ASCII digits,
    within Int32."""
    m = re.fullmatch(r"\s*([+-]?[0-9]+)\s*", text)
    if not m:
        return None
    value = int(m.group(1))
    return value if _INT32_MIN <= value <= _INT32_MAX else None


# ---------------------------------------------------------------- planning


def build_plan(paths: list[str], options: RenameOptions) -> list[RenamePlan]:
    """The preview for a whole selection, conflicts included. Counters advance
    per file, in the order given."""
    plans = [
        RenamePlan(path, _file_name(path), build_name(path, i, options), RenameStatus.OK)
        for i, path in enumerate(paths)
    ]
    return _classify(plans)


def build_name(path: str, index: int, options: RenameOptions) -> str:
    """Applies the masks to one file. Public so a dialog can preview one row."""
    file_name = _file_name(path)
    stem, extension = _stem_and_extension(file_name)

    name = _expand(options.name_mask, path, stem, extension, index, options)
    ext = _expand(options.extension_mask, path, stem, extension, index, options)

    name = _apply_case(name, options.case)

    combined = f"{name}.{ext}" if ext else name
    combined = _apply_search_replace(combined, options)
    return combined.strip()


# ---------------------------------------------------------------- placeholders


def _expand(mask: str, path: str, stem: str, extension: str, index: int,
            options: RenameOptions) -> str:
    if not mask:
        return ""

    try:
        stamp = time.localtime(os.stat(path).st_mtime)
    except (OSError, OverflowError, ValueError):
        stamp = time.localtime()

    def one(match: re.Match) -> str:
        body = match.group(1)
        # "[]" is nothing to expand; leave the brackets as typed.
        if not body:
            return match.group(0)

        kind, argument = body[0], body[1:]
        if kind == "N":
            return _slice(stem, argument)
        if kind == "E":
            return _slice(extension, argument)
        if kind == "C":
            return _counter(argument, index, options)
        if kind == "P":
            return _ancestor_name(path, 1)
        if kind == "G":
            return _ancestor_name(path, 2)
        formats = {
            "Y": "%Y", "M": "%m", "D": "%d", "h": "%H", "m": "%M", "s": "%S",
            "d": "%Y-%m-%d", "t": "%H-%M-%S",
        }
        if kind in formats:
            return time.strftime(formats[kind], stamp)
        return match.group(0)  # unknown placeholder passes through untouched

    return _TOKEN.sub(one, mask)


def _slice(value: str, argument: str) -> str:
    """The character-range forms, 1-based like Total Commander: bare = whole,
    "2" = one character, "2-5" = a range, "2-" = to the end, "2,5" = five
    characters from position 2. Out-of-range values clamp rather than fail."""
    if not argument:
        return value
    if not value:
        return ""

    comma = argument.find(",")
    if comma > 0:
        start = _try_int(argument[:comma])
        count = _try_int(argument[comma + 1 :])
        if start is None or count is None:
            return value
        return _substring(value, start, count)

    dash = argument.find("-")
    if dash > 0:
        start = _try_int(argument[:dash])
        if start is None:
            return value
        tail = argument[dash + 1 :]
        if not tail:
            return _substring(value, start, _INT32_MAX)
        to = _try_int(tail)
        return _substring(value, start, to - start + 1) if to is not None else value

    single = _try_int(argument)
    return _substring(value, single, 1) if single is not None else value


def _substring(value: str, one_based_start: int, count: int) -> str:
    start = max(0, one_based_start - 1)
    if start >= len(value) or count <= 0:
        return ""
    return value[start : start + min(count, len(value) - start)]


def _counter(argument: str, index: int, options: RenameOptions) -> str:
    """"[C]" uses the counter settings. Inline forms override them: "[C10]"
    starts at 10, "[C10+2]" steps by 2, "[C10+2:3]" pads to 3 digits."""
    start, step, digits = options.counter_start, options.counter_step, options.counter_digits

    if argument:
        rest = argument
        colon = rest.find(":")
        if colon >= 0:
            if (d := _try_int(rest[colon + 1 :])) is not None:
                digits = d
            rest = rest[:colon]
        plus = rest.find("+")
        if plus >= 0:
            if (st := _try_int(rest[plus + 1 :])) is not None:
                step = st
            rest = rest[:plus]
        if rest and (s := _try_int(rest)) is not None:
            start = s

    value = start + index * step
    # .NET's "000" custom format: the sign goes in front of the padded digits.
    text = str(abs(value)).zfill(max(1, digits))
    return "-" + text if value < 0 else text


def _ancestor_name(path: str, levels: int) -> str:
    folder = _directory_name(path)
    for _ in range(1, levels):
        if folder is None:
            break
        folder = _directory_name(folder)

    if not folder:
        return ""

    name = _file_name(folder.rstrip("/"))
    # The root has no name; C# strips ":" and "\" from "C:\", here "/" goes.
    return name if name else folder.replace("/", "")


# ---------------------------------------------------------------- post-processing


def _apply_case(value: str, mode: LetterCase) -> str:
    if not value:
        return value
    if mode == LetterCase.LOWER:
        return value.lower()
    if mode == LetterCase.UPPER:
        return value.upper()
    if mode == LetterCase.FIRST_UPPER:
        return value[0].upper() + value[1:].lower()
    if mode == LetterCase.TITLE_CASE:
        out = []
        at_start = True
        for c in value:
            out.append(c.upper() if at_start else c.lower())
            at_start = not c.isalnum()
        return "".join(out)
    return value


def dotnet_regex(pattern: str) -> str:
    """Accepts .NET's named-group spelling "(?<name>...)" as Python's
    "(?P<name>...)"; lookbehinds "(?<=" and "(?<!" are left alone."""
    return re.sub(r"\(\?<(?![=!])", "(?P<", pattern)


def _dotnet_replacement(replacement: str):
    """Turns a .NET replacement string ($1, ${name}, $$, $&, $`, $', $+, $_)
    into a function for re.sub. Anything that is not a valid reference is kept
    literally, as .NET does."""

    def expand(m: re.Match) -> str:
        out: list[str] = []
        i, n = 0, len(replacement)
        groups = m.re.groups
        names = m.re.groupindex
        while i < n:
            ch = replacement[i]
            if ch != "$" or i + 1 >= n:
                out.append(ch)
                i += 1
                continue
            nxt = replacement[i + 1]
            if nxt == "$":
                out.append("$")
                i += 2
            elif nxt.isascii() and nxt.isdigit():
                # Longest run of digits that still names a group.
                j = i + 1
                while j < n and replacement[j].isascii() and replacement[j].isdigit():
                    j += 1
                k = j
                while k > i + 1 and int(replacement[i + 1 : k]) > groups:
                    k -= 1
                if k > i + 1:
                    out.append(m.group(int(replacement[i + 1 : k])) or "")
                    i = k
                else:
                    out.append(ch)
                    i += 1
            elif nxt == "{":
                close = replacement.find("}", i + 2)
                ref = replacement[i + 2 : close] if close > 0 else ""
                if ref.isascii() and ref.isdigit() and int(ref) <= groups:
                    out.append(m.group(int(ref)) or "")
                    i = close + 1
                elif ref in names:
                    out.append(m.group(ref) or "")
                    i = close + 1
                else:
                    out.append(ch)
                    i += 1
            elif nxt == "&":
                out.append(m.group(0))
                i += 2
            elif nxt == "`":
                out.append(m.string[: m.start()])
                i += 2
            elif nxt == "'":
                out.append(m.string[m.end() :])
                i += 2
            elif nxt == "+":
                out.append((m.group(groups) or "") if groups else "")
                i += 2
            elif nxt == "_":
                out.append(m.string)
                i += 2
            else:
                out.append(ch)
                i += 1
        return "".join(out)

    return expand


def _apply_search_replace(value: str, options: RenameOptions) -> str:
    if not options.search_for:
        return value

    flags = 0 if options.case_sensitive else re.IGNORECASE
    try:
        if options.use_regex:
            pattern = re.compile(dotnet_regex(options.search_for), flags)
            return pattern.sub(_dotnet_replacement(options.replace_with), value)
        replacement = options.replace_with
        return re.sub(re.escape(options.search_for), lambda _m: replacement, value, flags=flags)
    except re.error:
        return value  # half-typed regular expression; leave the name alone


# ---------------------------------------------------------------- conflicts


def _is_invalid(name: str) -> bool:
    """A Linux file name cannot be blank, hold "/" or NUL, or be "." or ".."."""
    return (
        not name
        or name.isspace()
        or "/" in name
        or "\0" in name
        or name in (".", "..")
    )


def _classify(plans: list[RenamePlan]) -> list[RenamePlan]:
    # Names claimed by this batch, so two files cannot be sent to the same
    # place. Exact comparison: Linux names are case-sensitive.
    claimed: dict[str, int] = {}

    for i, plan in enumerate(plans):
        status = RenameStatus.OK

        if _is_invalid(plan.new_name):
            status = RenameStatus.INVALID
        elif plan.new_name == plan.old_name:
            status = RenameStatus.UNCHANGED
        else:
            folder = _directory_name(plan.full_path) or ""
            key = os.path.join(folder, plan.new_name)

            if key in claimed:
                status = RenameStatus.DUPLICATE
            elif _exists_on_disk(key, plan.full_path):
                # A file only in the way because it is about to move counts as free.
                blocker_moves = any(
                    p is not plan and p.full_path == key and p.new_name != p.old_name
                    for p in plans
                )
                if not blocker_moves:
                    status = RenameStatus.EXISTS

            if status == RenameStatus.OK:
                claimed[key] = i

        plans[i] = replace(plan, status=status)

    return plans


def _exists_on_disk(candidate: str, own_path: str) -> bool:
    """lexists rather than exists: a broken symlink would still be replaced."""
    if candidate == own_path:
        return False
    return os.path.lexists(candidate)


# ---------------------------------------------------------------- execution


def _message(ex: BaseException) -> str:
    return getattr(ex, "strerror", None) or str(ex)


def _move(source: str, target: str) -> None:
    """Like .NET's File.Move/Directory.Move: refuses to overwrite, which
    os.rename on Linux would otherwise do silently."""
    if os.path.lexists(target):
        raise FileExistsError(17, "File exists", target)
    os.rename(source, target)


def apply(plans: list[RenamePlan]) -> RenameOutcome:
    """Renames in two passes through temporary names, so a batch can swap names
    round (a to b, b to a) without one rename standing on another."""
    errors: list[str] = []
    undo: list[tuple[str, str]] = []
    staged: list[tuple[str, str, str]] = []  # (temp, final, original)

    for plan in plans:
        if not plan.will_rename:
            continue
        folder = _directory_name(plan.full_path) or ""
        temp = os.path.join(folder, f"~lin{uuid.uuid4().hex}.tmp")
        try:
            _move(plan.full_path, temp)
            staged.append((temp, os.path.join(folder, plan.new_name), plan.full_path))
        except OSError as ex:
            errors.append(f"{plan.old_name}: {_message(ex)}")

    for temp, final, original in staged:
        try:
            _move(temp, final)
            undo.append((final, original))
        except OSError as ex:
            errors.append(f"{_file_name(final)}: {_message(ex)}")
            try:
                _move(temp, original)
            except OSError:
                pass  # leave the temp for the user to find

    return RenameOutcome(len(undo), errors, undo)


def revert(undo: list[tuple[str, str]]) -> RenameOutcome:
    """Puts a completed batch back, newest first."""
    errors: list[str] = []
    done = 0
    for source, target in reversed(undo):
        try:
            _move(source, target)
            done += 1
        except OSError as ex:
            errors.append(f"{_file_name(source)}: {_message(ex)}")
    return RenameOutcome(done, errors, [])
