# Lin Commander

A two-pane file manager for Linux, in the Total Commander style.

This is a port of [MAC Commander](https://github.com/Dazzer1234567/MAC_Commander) — a macOS
app written in Swift/SwiftUI — rebuilt in Python 3 + GTK4/libadwaita. SwiftUI
does not exist outside Apple platforms and the original leans on `NSWorkspace`,
`NSPasteboard`, `NSEvent` monitors and `FileManager.trashItem`, so nothing could
be recompiled. Every behaviour was ported by reading the Swift source rather
than the Mac README, which turned out to understate the app in six places (see
[Differences from the Mac version](#differences-from-the-mac-version)).

## Installing

```sh
sudo apt install gir1.2-gtk-4.0 gir1.2-adw-1 libarchive-tools
./install.sh          # adds it to the desktop menu; user-local, no root
```

`libarchive-tools` provides **`bsdtar`**, which is what makes archive browsing
work. GNU `tar` is not a substitute — it cannot read zip, 7z, iso or rar.

Optional, for running the test suite headlessly: `sudo apt install python3-pytest xvfb`.

There is nothing to compile and no Python packages to install; the app uses only
what `python3-gi` already provides.

## Running

```sh
./lin-commander                       # or: python3 -m lin_commander
./lin-commander ~/Documents ~/Music    # open the two panes at given folders
```

## The idea

Two panes side by side. One is active — it has an orange border. Everything you
do happens *from* the active pane *to* the other one, so copying is F5 rather
than a drag across the screen.

**The cursor and marks are different things.** The cursor is the pale blue
highlight; it is just where you are. Marks are what you make with the space bar,
and they show up red. Commands act on the marks, falling back to the cursor when
nothing is marked. That means you can wander around with the arrow keys, marking
things as you go, then hit F5 once.

## Keyboard

Everything the Mac version bound to ⌘ is on Ctrl here. F-keys are unchanged.
A few Linux conventions are added alongside, marked **+**.

| | |
|---|---|
| **Switch pane** | `Tab` · `Ctrl+\` |
| Enter folder / open file | `Return` · `Ctrl+↓` |
| Enclosing folder | `Backspace` · `Ctrl+↑` · **+** `Alt+↑` |
| Back / Forward | `Ctrl+[` / `Ctrl+]` · **+** `Alt+←` / `Alt+→` |
| Home | `Ctrl+Shift+H` |
| Refresh both panes | `Ctrl+R` |
| **Mark / unmark** | `Space` |
| Mark a range | `Shift+click` |
| Mark all / invert / none | `Ctrl+Alt+A` / `Ctrl+Alt+I` / `Ctrl+Alt+U` |
| Select all / invert / none | `Ctrl+A` / `Ctrl+Shift+A` / `Ctrl+Shift+D` |
| Rename | `F2` · `Ctrl+Shift+E` |
| Copy to other pane | `F5` · `Ctrl+Shift+C` |
| Move to other pane | `F6` · `Ctrl+Shift+M` |
| New folder | `F7` · `Ctrl+Shift+N` |
| Move to Trash | `F8` · `Ctrl+Delete` |
| Undo | `Ctrl+Z` |
| Look inside an archive | `Ctrl+Y` |
| Extract to other pane | `Ctrl+E` |
| Filter this folder | `Ctrl+F` |
| Show hidden files | `Ctrl+Shift+.` · **+** `Ctrl+H` |
| Swap panes | `Ctrl+U` |
| Point other pane here | `Ctrl+Shift+=` |
| Equal pane widths | `Ctrl+Alt+=` |
| Bookmark this folder | `Ctrl+D` |
| Link folder to the top bar | `Ctrl+L` |
| Copy name / full path | `Ctrl+Alt+P` / `Ctrl+Alt+F` |
| Show in file manager | `Ctrl+Shift+R` |
| Open terminal here | `Ctrl+Shift+T` |
| Keyboard shortcuts | `F1` |

`Space`, `Backspace`, `Tab` and `Return` are handled by the pane itself rather
than being application shortcuts. An application shortcut fires even while a
text field has focus, and you would never be able to type a space into the
filter box or a rename field.

## Archives

Press `Return` on a `.zip`, `.tar.gz`, `.7z` and you go *inside* it. Nothing is
unpacked: the listing is read from the archive's table of contents, so even a
large archive opens instantly. Filtering, marking and sorting all work in there,
and the breadcrumb reads as one continuous route — `Documents › backup.zip › src`.

Archives are read-only. Copying out is allowed; renaming, deleting or moving
inside one is refused with an explanation. Opening a file inside extracts a
throwaway copy to the cache directory and opens that, so edits do not travel
back into the archive.

`Ctrl+Y` peeks at the top level without going in. `Ctrl+E` extracts to the other
pane, each archive into its own folder named after it.

Handled: zip, jar, war, ipa, cbz, tar, tgz, tbz, tbz2, txz, tzst, gz, bz2, xz,
zst, lz4, 7z, rar, cbr, iso, cpio, ar, lha, lzh.

## Deleting is always recoverable

`F8` moves things to the XDG trash — the same one your desktop's file manager
uses — so anything deleted can be restored. Nothing is ever unlinked. Replacing
a file during a copy also trashes the old one first, and undoing a copy trashes
what the copy created.

Two consequences worth knowing:

- Trashing only works on filesystems that have a trash directory. On `/tmp`
  (tmpfs here) or a FAT USB stick without `.Trash-1000`, the delete fails and
  says so, rather than silently destroying the file.
- Undo refuses to overwrite. If something new has appeared where a file used to
  be, undo tells you instead of clobbering it.

Undo remembers the last 20 operations.

## Configuration

`~/.config/lin-commander/`

| File | What |
|---|---|
| `bookmarks.json` | The bookmark menu |
| `links.json` | Folders pinned to the top bar with `Ctrl+L` |
| `settings.json` | Window size, and `terminal` |

Set `"terminal"` in `settings.json` to override which terminal `Ctrl+Shift+T`
opens; otherwise it tries `$TERMINAL`, then `x-terminal-emulator`, then a list of
common ones. All three files are written atomically, and a corrupt one falls
back to defaults rather than stopping the app from starting.

## Differences from the Mac version

Where the Mac README and the Mac code disagreed, the code won.

1. **Marks have their own commands.** The Mac README lists only Select
   All/Invert/None. The code also had Mark All, Invert Marks and Unmark All on
   separate shortcuts, and it is *marks* that commands act on.
2. Extracting the same archive twice gives `name 2`, which the Mac README does
   not mention.
3. The Mac README says `Delete` goes up a level; the code binds Backspace.
4. `Home` and `Equal Pane Widths` exist in the Mac app but are absent from its
   shortcut table.

Genuinely different on Linux:

- **Show in File Manager** uses the freedesktop `FileManager1` interface to
  select the file. Not every desktop provides it — this Raspberry Pi does not —
  in which case it falls back to opening the enclosing folder, without the file
  selected.
- **macOS packages** (`.app`, `.rtfd`) have no Linux equivalent, so a directory
  is simply a directory.
- **Dragging between panes works here.** It was a known gap on macOS, where
  making rows draggable broke clicking and double-clicking. GTK keeps those
  gestures separate. Dropping onto a pane moves the files there.
- **Rubber-band selection is off**, because it competes with dragging for the
  same press-and-drag gesture. Marking with Space is the idiom this app is
  built around.
- The centre strip's direction arrow lives in the button label (`Copy ▸`)
  rather than being a mirrored glyph, which at 15px was impossible to read.

## Tests

```sh
python3 -m pytest tests/ -q
```

216 tests. The model layer — archive parsing, transfers, undo, sorting, marks —
is tested with no display at all, which is deliberate: those are the parts that
cannot be debugged by looking at the screen. Archive parsing is checked against
real zip, tar.gz and 7z files produced by the real tools, and the trash test
does a genuine round-trip through `~/.local/share/Trash` including the
`.trashinfo` record that makes Restore work.

`tests/test_gui_smoke.py` builds the actual window under Xvfb and drives it, to
catch what only a realised widget tree shows.

## Layout

```
lin_commander/
  models/       no widgets anywhere in here, which is what makes it testable
    archive.py, archive_index.py    bsdtar table-of-contents parsing
    file_item.py, pane.py           one row; one pane and its list models
    transfer.py                     copy/move/extract, conflicts, cancellation
    state.py                        the two panes, every command, undo
    bookmarks.py, paths.py, shell.py
  views/
    window.py, pane_view.py, center_bar.py, dialogs.py, actions.py, icons.py
  style.css
```

## Troubleshooting

**The window renders oddly.** GTK 4.18 defaults to the Vulkan renderer, and the
Pi's V3D Vulkan driver is not a safe bet, so the launcher asks for OpenGL. If
that still misbehaves, the software renderer always works:

```sh
GSK_RENDERER=cairo ./lin-commander
```

Valid values on GTK 4.18 are `opengl`, `vulkan` and `cairo`. The old `gl` name
was removed and only produces a warning before falling back.

**"bsdtar is not installed."** `sudo apt install libarchive-tools`.
