"""Path helpers, config persistence and FileItem — all headless."""

import json
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from lin_commander.models import bookmarks, file_item, paths
from lin_commander.models.archive_index import DISTANT_PAST, ArchiveNode


# --- extension / base_name, matching Foundation's URL.pathExtension --------

@pytest.mark.parametrize(
    "name,ext,stem",
    [
        ("report.pdf", "pdf", "report"),
        ("site.tar.gz", "gz", "site.tar"),
        (".gitignore", "", ".gitignore"),   # a leading dot is not an extension
        (".config.json", "json", ".config"),
        ("noext", "", "noext"),
        ("a.b.c", "c", "a.b"),
        ("trailing.", "", "trailing."),
        ("", "", ""),
    ],
)
def test_extension_and_base_name(name, ext, stem):
    assert paths.extension(name) == ext
    assert paths.base_name(name) == stem


# --- unique_path, the Keep Both rule (Transfer.swift:240-254) --------------

def test_unique_path_returns_input_when_free(tmp_path):
    target = str(tmp_path / "report.pdf")
    assert paths.unique_path(target) == target


def test_unique_path_counts_up_keeping_the_extension(tmp_path):
    (tmp_path / "report.pdf").write_text("a")
    assert paths.unique_path(str(tmp_path / "report.pdf")) == str(
        tmp_path / "report 2.pdf"
    )

    (tmp_path / "report 2.pdf").write_text("b")
    (tmp_path / "report 3.pdf").write_text("c")
    assert paths.unique_path(str(tmp_path / "report.pdf")) == str(
        tmp_path / "report 4.pdf"
    )


def test_unique_path_without_extension(tmp_path):
    (tmp_path / "notes").mkdir()
    assert paths.unique_path(str(tmp_path / "notes")) == str(tmp_path / "notes 2")


def test_unique_path_sees_broken_symlinks(tmp_path):
    """lexists, not exists — a dangling link still occupies the name."""
    os.symlink(tmp_path / "nowhere", tmp_path / "link.txt")
    assert paths.unique_path(str(tmp_path / "link.txt")) == str(tmp_path / "link 2.txt")


# --- is_ancestor, the guard against moving a folder into itself ------------

@pytest.mark.parametrize(
    "ancestor,path,expected",
    [
        ("/a/b", "/a/b/c", True),
        ("/a/b", "/a/b", True),
        ("/a/b", "/a/bc", False),
        ("/a/b", "/a", False),
        ("/", "/anything", True),
    ],
)
def test_is_ancestor(ancestor, path, expected):
    assert paths.is_ancestor(ancestor, path) is expected


def test_display_size():
    assert paths.display_size(0, True) == "—"
    assert paths.display_size(5000, False)
    assert "—" not in paths.display_size(5000, False)


# --- config persistence ---------------------------------------------------

@pytest.fixture
def config_home(tmp_path, monkeypatch):
    """Redirects XDG_CONFIG_HOME so tests never touch the real config."""
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    monkeypatch.setattr(paths, "config_dir", lambda: str(tmp_path / "lin-commander"))
    return tmp_path / "lin-commander"


def test_bookmarks_start_with_the_starter_set(config_home):
    store = bookmarks.BookmarkStore()
    names = [b.name for b in store.items]
    assert "Home" in names
    assert "Filesystem" in names
    # Only folders that exist are offered.
    assert all(os.path.isdir(b.path) for b in store.items)


def test_links_start_empty(config_home):
    assert bookmarks.LinkStore().items == []


def test_add_persists_and_round_trips(config_home, tmp_path):
    folder = tmp_path / "somewhere"
    folder.mkdir()

    store = bookmarks.LinkStore()
    assert store.add(str(folder)) is True
    assert store.add(str(folder)) is False  # already linked

    reloaded = bookmarks.LinkStore()
    assert [b.path for b in reloaded.items] == [str(folder)]
    assert [b.name for b in reloaded.items] == ["somewhere"]
    assert reloaded.items[0].id == store.items[0].id  # ids survive


def test_root_is_labelled_filesystem(config_home):
    store = bookmarks.LinkStore()
    store.add("/")
    assert store.items[0].name == "Filesystem"


def test_remove_and_remove_all(config_home, tmp_path):
    for name in ("a", "b"):
        (tmp_path / name).mkdir()
    store = bookmarks.LinkStore()
    store.add(str(tmp_path / "a"))
    store.add(str(tmp_path / "b"))

    store.remove(store.items[0])
    assert [b.name for b in store.items] == ["b"]
    assert [b.name for b in bookmarks.LinkStore().items] == ["b"]

    store.remove_all()
    assert bookmarks.LinkStore().items == []


def test_move_reorders_and_persists(config_home, tmp_path):
    for name in ("a", "b", "c"):
        (tmp_path / name).mkdir()
    store = bookmarks.LinkStore()
    for name in ("a", "b", "c"):
        store.add(str(tmp_path / name))

    store.move(0, 2)
    assert [b.name for b in store.items] == ["b", "c", "a"]
    assert [b.name for b in bookmarks.LinkStore().items] == ["b", "c", "a"]

    store.move(99, 0)  # out of range is ignored, not a crash
    assert [b.name for b in store.items] == ["b", "c", "a"]


def test_corrupt_config_falls_back_to_defaults(config_home):
    config_home.mkdir(parents=True, exist_ok=True)
    (config_home / "links.json").write_text("{ this is not json")
    assert bookmarks.LinkStore().items == []

    (config_home / "bookmarks.json").write_text("[]")  # wrong shape
    assert any(b.name == "Home" for b in bookmarks.BookmarkStore().items)


def test_entries_missing_a_path_are_dropped_not_fatal(config_home):
    config_home.mkdir(parents=True, exist_ok=True)
    (config_home / "links.json").write_text(
        json.dumps({"version": 1, "items": [{"name": "ok", "path": "/tmp"},
                                            {"name": "broken"},
                                            "garbage"]})
    )
    assert [b.name for b in bookmarks.LinkStore().items] == ["ok"]


def test_write_is_atomic_leaving_no_tmp_file(config_home, tmp_path):
    (tmp_path / "x").mkdir()
    store = bookmarks.LinkStore()
    store.add(str(tmp_path / "x"))
    assert not list(config_home.glob("*.tmp"))


def test_settings_round_trip(config_home):
    settings = bookmarks.Settings()
    assert settings.width == 1180 and settings.height == 700  # App.swift:13
    settings.terminal = "lxterminal"
    settings.width = 900
    settings.save()

    assert bookmarks.Settings().terminal == "lxterminal"
    assert bookmarks.Settings().width == 900


# --- FileItem -------------------------------------------------------------

def _rows_for(directory):
    from gi.repository import Gio

    enumerator = Gio.File.new_for_path(str(directory)).enumerate_children(
        file_item.QUERY_ATTRIBUTES, Gio.FileQueryInfoFlags.NOFOLLOW_SYMLINKS, None
    )
    rows = {}
    while (info := enumerator.next_file(None)) is not None:
        row = file_item.from_file_info(info, str(directory))
        rows[row.name] = row
    return rows


def test_file_item_from_disk(tmp_path):
    (tmp_path / "folder").mkdir()
    (tmp_path / "report.pdf").write_bytes(b"x" * 1234)
    (tmp_path / ".hidden.txt").write_text("h")
    os.symlink(tmp_path / "report.pdf", tmp_path / "link.pdf")

    rows = _rows_for(tmp_path)

    folder = rows["folder"]
    assert folder.is_directory and folder.navigable
    assert folder.ext == "" and folder.base_name == "folder"
    assert folder.display_size == "—"

    report = rows["report.pdf"]
    assert not report.is_directory
    assert report.ext == "pdf" and report.base_name == "report"
    assert report.size == 1234
    assert report.display_size != "—"
    assert report.icon is not None
    assert report.display_date != "—"

    assert rows[".hidden.txt"].is_hidden is True
    assert rows["report.pdf"].is_hidden is False
    assert rows["link.pdf"].is_symlink is True


def test_symlink_to_directory_is_still_navigable(tmp_path):
    (tmp_path / "real").mkdir()
    os.symlink(tmp_path / "real", tmp_path / "alias")
    rows = _rows_for(tmp_path)
    assert rows["alias"].is_symlink is True
    assert rows["alias"].navigable is True


def test_file_item_from_archive_node():
    node = ArchiveNode(
        path="proj/src/main.py", name="main.py", is_directory=False,
        size=12, modified=DISTANT_PAST,
    )
    row = file_item.from_archive_node(node, "/x/t.zip")

    assert row.is_virtual is True
    assert row.archive_path == "proj/src/main.py"
    assert row.path == "/x/t.zip/proj/src/main.py"  # synthetic, never on disk
    assert row.ext == "py" and row.base_name == "main"
    assert row.display_date == "—"  # no date in the listing
    assert row.icon is not None


def test_set_marked_only_notifies_on_real_changes():
    """Cells repaint on notify::marked, and marks are re-applied across the
    whole store after every reload — so a no-op write must stay silent.
    """
    row = file_item.FileItem(
        path="/x", name="x", is_directory=False, is_symlink=False,
        is_hidden=False, size=0, modified=0.0, icon=None,
    )
    seen = []
    row.connect("notify::marked", lambda *_: seen.append(row.marked))
    row.set_marked(True)
    row.set_marked(True)  # unchanged, so no second emission
    row.set_marked(False)
    row.set_marked(False)
    assert seen == [True, False]


def test_icon_lookup_is_cached():
    first = file_item.icon_for_name("a.txt", False)
    assert file_item.icon_for_name("b.txt", False) is first
    assert file_item.icon_for_name("folder", True) is not first
