"""Archive parsing tests — the highest-risk part of the port, so they run first
and against real archives produced by the real tools.
"""

import os
import subprocess
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from lin_commander.models import archive
from lin_commander.models.archive_index import DISTANT_PAST, ArchiveIndex, parse_line


@pytest.fixture(scope="module")
def tree(tmp_path_factory):
    """A directory with the shapes that break naive parsers: spaces in names,
    a deep path, a top-level loose file, and an empty folder.
    """
    root = tmp_path_factory.mktemp("tree")
    (root / "proj" / "src").mkdir(parents=True)
    (root / "proj" / "docs").mkdir()
    (root / "top").mkdir()
    (root / "empty").mkdir()
    (root / "proj" / "src" / "main.py").write_text("hello world\n")
    (root / "proj" / "src" / "file with spaces.txt").write_text("x\n")
    (root / "proj" / "docs" / "big.txt").write_text("a" * 5000)
    (root / "top" / "readme.md").write_text("r\n")
    (root / "loose.txt").write_text("loose\n")
    return root


@pytest.fixture(scope="module")
def archives(tree, tmp_path_factory):
    out = tmp_path_factory.mktemp("archives")
    members = ["proj", "top", "empty", "loose.txt"]
    subprocess.run(["zip", "-qr", str(out / "t.zip"), *members], cwd=tree, check=True)
    subprocess.run(["tar", "czf", str(out / "t.tar.gz"), *members], cwd=tree, check=True)
    subprocess.run(
        ["7z", "a", "-bso0", "-bsp0", str(out / "t.7z"), *members],
        cwd=tree, check=True, stdout=subprocess.DEVNULL,
    )
    return {name: str(out / f"t.{name}") for name in ("zip", "tar.gz", "7z")}


ALL_FORMATS = ["zip", "tar.gz", "7z"]


# --- parse_line, the nine-field rule --------------------------------------

def test_parse_line_file():
    node = parse_line("-rw-rw-r--  0 1000   1000       12 Aug 22 16:10 proj/src/main.py")
    assert node is not None
    assert node.path == "proj/src/main.py"
    assert node.name == "main.py"
    assert node.is_directory is False
    assert node.size == 12


def test_parse_line_directory_strips_trailing_slash():
    node = parse_line("drwxrwxr-x  0 1000   1000        0 Aug 22 16:10 proj/src/")
    assert node.path == "proj/src"
    assert node.name == "src"
    assert node.is_directory is True


def test_parse_line_keeps_spaces_in_path():
    """The path is the ninth field and everything after it — only eight splits."""
    node = parse_line(
        "-rw-rw-r--  0 1000   1000        2 Aug 22 16:10 proj/src/file with spaces.txt"
    )
    assert node.path == "proj/src/file with spaces.txt"
    assert node.name == "file with spaces.txt"


def test_parse_line_strips_leading_dot_slash():
    node = parse_line("-rw-r--r--  0 u  g  5 Aug 22 16:10 ./loose.txt")
    assert node.path == "loose.txt"


def test_parse_line_rejects_dot_and_short_lines():
    assert parse_line("drwxr-xr-x  0 u  g  0 Aug 22 16:10 ./") is None
    assert parse_line("too few fields") is None
    assert parse_line("") is None


def test_parse_line_year_form_and_time_form():
    old = parse_line("-rw-r--r--  0 u  g  5 Aug 19 2019 old.txt")
    recent = parse_line("-rw-r--r--  0 u  g  5 Aug 19 13:37 new.txt")
    assert old.modified != DISTANT_PAST
    assert recent.modified != DISTANT_PAST
    assert old.modified < recent.modified


def test_parse_line_bad_date_is_distant_past_not_a_crash():
    node = parse_line("-rw-r--r--  0 u  g  5 Xxx 99 zzzz weird.txt")
    assert node is not None and node.modified == DISTANT_PAST


# --- ArchiveIndex tree building -------------------------------------------

def test_index_synthesises_missing_intermediate_directories():
    """Some archives list only leaves. Every ancestor must still appear."""
    listing = "-rw-r--r--  0 u  g  5 Aug 22 16:10 a/b/c/deep.txt"
    index = ArchiveIndex("x.zip", listing)
    assert [n.name for n in index.children("")] == ["a"]
    assert [n.name for n in index.children("a")] == ["b"]
    assert [n.name for n in index.children("a/b")] == ["c"]
    assert [n.name for n in index.children("a/b/c")] == ["deep.txt"]
    assert index.children("a")[0].is_directory is True


def test_index_directory_entry_beats_same_named_file():
    listing = (
        "-rw-r--r--  0 u  g  5 Aug 22 16:10 thing\n"
        "-rw-r--r--  0 u  g  5 Aug 22 16:10 thing/inner.txt"
    )
    index = ArchiveIndex("x.zip", listing)
    root = {n.name: n for n in index.children("")}
    assert root["thing"].is_directory is True
    assert root["thing"].size == 0


def test_index_empty_directory_still_gets_a_bucket():
    listing = "drwxr-xr-x  0 u  g  0 Aug 22 16:10 empty/"
    index = ArchiveIndex("x.zip", listing)
    assert index.contains_directory("empty")
    assert index.children("empty") == []


def test_index_root_is_always_a_directory():
    assert ArchiveIndex("x.zip", "").contains_directory("")


# --- against real archives ------------------------------------------------

@pytest.mark.parametrize("fmt", ALL_FORMATS)
def test_index_of_real_archive(archives, fmt):
    index = archive.index_of(archives[fmt])
    assert sorted(n.name for n in index.children("")) == [
        "empty", "loose.txt", "proj", "top",
    ]
    assert sorted(n.name for n in index.children("proj")) == ["docs", "src"]
    assert sorted(n.name for n in index.children("proj/src")) == [
        "file with spaces.txt", "main.py",
    ]
    src = {n.name: n for n in index.children("proj/src")}
    assert src["main.py"].size == 12
    assert src["main.py"].is_directory is False
    assert index.children("proj/docs")[0].size == 5000


@pytest.mark.parametrize("fmt", ALL_FORMATS)
def test_verbose_and_plain_listings_agree(archives, fmt):
    """-tvf is what we parse; -tf is the ground truth. Every real path must
    survive parsing, or files would silently vanish from the pane.
    """
    path = archives[fmt]
    plain = subprocess.run(
        [archive.TOOL, "-tf", path], capture_output=True, check=True,
        env=dict(os.environ, LC_ALL="C"),
    ).stdout.decode()
    expected = set()
    for line in plain.split("\n"):
        line = line[2:] if line.startswith("./") else line
        line = line.rstrip("/")
        if line and line != ".":
            expected.add(line)

    index = archive.index_of(path)
    seen = {
        node.path
        for parent in [""] + sorted(expected)
        for node in index.children(parent)
    }
    assert expected <= seen, f"lost from -tvf: {expected - seen}"


@pytest.mark.parametrize("fmt", ALL_FORMATS)
def test_list_top_level(archives, fmt):
    listing = archive.list_top_level(archives[fmt])
    names = [e.name for e in listing.top_level]
    # Folders sort before plain files, each group naturally sorted.
    assert names == ["empty", "proj", "top", "loose.txt"]
    by_name = {e.name: e for e in listing.top_level}
    assert by_name["proj"].is_directory and by_name["proj"].child_count == 2
    assert by_name["empty"].child_count == 0
    assert by_name["loose.txt"].is_directory is False
    assert listing.total_entries >= 6


@pytest.mark.parametrize("fmt", ALL_FORMATS)
def test_extract_entries_with_strip(archives, fmt, tmp_path):
    """Copying "proj/src/main.py" while inside "proj/src" must land bare."""
    dest = tmp_path / f"out-{fmt}"
    archive.extract_entries(
        ["proj/src/main.py"], archives[fmt], str(dest), stripping_components=2
    )
    assert (dest / "main.py").read_text() == "hello world\n"


@pytest.mark.parametrize("fmt", ALL_FORMATS)
def test_extract_all(archives, fmt, tmp_path):
    dest = tmp_path / f"full-{fmt}"
    archive.extract_all(archives[fmt], str(dest))
    assert (dest / "proj" / "src" / "file with spaces.txt").exists()
    assert (dest / "loose.txt").read_text() == "loose\n"


def test_index_cache_invalidates_on_change(archives, tmp_path):
    import shutil
    copy = tmp_path / "c.zip"
    shutil.copy(archives["zip"], copy)
    first = archive.index_of(str(copy))
    assert archive.index_of(str(copy)) is first  # cached, same object

    (tmp_path / "extra.txt").write_text("new\n")
    subprocess.run(["zip", "-qj", str(copy), str(tmp_path / "extra.txt")], check=True)
    rebuilt = archive.index_of(str(copy))
    assert rebuilt is not first  # size and mtime changed, so the stamp did too
    assert "extra.txt" in {n.name for n in rebuilt.children("")}


def test_error_carries_first_stderr_line(tmp_path):
    junk = tmp_path / "not-an-archive.zip"
    junk.write_text("this is not a zip file")
    with pytest.raises(archive.ArchiveError) as excinfo:
        archive.index_of(str(junk))
    message = str(excinfo.value)
    assert message and "bsdtar: " not in message


# --- helpers --------------------------------------------------------------

@pytest.mark.parametrize(
    "path,expected",
    [
        ("/x/site.tar.gz", "site"),
        ("/x/photos.zip", "photos"),
        ("/x/data.tar", "data"),
        ("/x/backup.tar.bz2", "backup"),
        ("/x/noext", "noext"),
    ],
)
def test_base_name(path, expected):
    assert archive.base_name(path) == expected


@pytest.mark.parametrize(
    "path,expected",
    [
        ("/x/a.zip", True), ("/x/a.ZIP", True), ("/x/a.tar.gz", True),
        ("/x/a.7z", True), ("/x/a.rar", True), ("/x/a.iso", True),
        ("/x/a.txt", False), ("/x/noext", False), ("/x/.hidden", False),
    ],
)
def test_is_archive(path, expected):
    assert archive.is_archive(path) is expected


def test_natural_key_sorts_numerically():
    names = ["file10.txt", "file2.txt", "File1.txt"]
    assert sorted(names, key=archive.natural_key) == [
        "File1.txt", "file2.txt", "file10.txt",
    ]


# --- backfill: the safety net for verbose layouts we cannot generate here ---

def test_backfill_rescues_paths_the_verbose_parse_lost():
    """Simulates a format whose -tvf line does not split into nine fields."""
    index = ArchiveIndex("x.rar", "garbage line that will not parse\n")
    assert index.children("") == []
    rescued = index.backfill({"proj": True, "proj/src": True, "proj/src/a.txt": False})
    assert rescued == 3
    assert [n.name for n in index.children("")] == ["proj"]
    assert index.children("")[0].is_directory is True
    assert [n.name for n in index.children("proj/src")] == ["a.txt"]
    assert index.children("proj/src")[0].is_directory is False


def test_backfill_infers_directories_from_children():
    """A -tf listing that omits the trailing slash on folders still works."""
    index = ArchiveIndex("x.rar", "")
    index.backfill({"a/b.txt": False})
    assert index.children("")[0].name == "a"
    assert index.children("")[0].is_directory is True


def test_backfill_is_a_no_op_when_parsing_worked():
    listing = "-rw-r--r--  0 u  g  5 Aug 22 16:10 a/b.txt"
    index = ArchiveIndex("x.zip", listing)
    assert index.backfill({"a": True, "a/b.txt": False}) == 0
    assert index.children("a")[0].size == 5  # real size kept, not zeroed


@pytest.mark.parametrize("fmt", ALL_FORMATS)
def test_backfill_adds_nothing_for_real_archives(archives, fmt):
    """If this ever starts rescuing entries, the verbose parse has regressed."""
    path = archives[fmt]
    listing = subprocess.run(
        [archive.TOOL, "-tvf", path], capture_output=True, check=True,
        env=dict(os.environ, LC_ALL="C"),
    ).stdout.decode()
    index = ArchiveIndex(path, listing)
    assert index.backfill(archive._plain_paths(path)) == 0
