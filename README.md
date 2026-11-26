# Lin Commander

A two-pane file manager for Linux, in the Total Commander tradition.

Lin Commander is the Linux port of [DAZ Commander](https://github.com/Dazzer1234567/DAZ_Commander)
(C#/WPF, Windows), rebuilt in Python 3 + GTK4. It has the same interface and the same
features: the same bars, buttons, keys, dialogs, colours and wording. The DAZ source code
was the spec, not its README, which lags behind the code. Where Windows has no Linux
equivalent the nearest one is used; these are listed under
[Differences from DAZ Commander](#differences-from-daz-commander).

## Installing and running

```sh
sudo apt install gir1.2-gtk-4.0 gir1.2-adw-1 gir1.2-rsvg-2.0
./install.sh                        # adds it to the desktop menu; user-local, no root
./lin-commander                     # or: python3 -m lin_commander
./lin-commander ~/Documents ~/Music # open the two panes at given folders
```

Nothing needs compiling and no Python packages need installing. Zip support is Python's
own `zipfile`.

## The window, top to bottom

| | |
|---|---|
| **Settings menu** | Multi-rename tool (`Ctrl+M`), Colours (Dark / Light), Interface size (75%–200% in steps of 25%, Bigger `Ctrl++`, Smaller `Ctrl+-`, 100% `Ctrl+0`), Show hidden files (`Ctrl+H`) |
| **Workspace toolbar** | Workspace picker (right-click it to rename or delete), shortcut buttons, then the tool buttons: `+` adds another row of shortcuts, pack, unpack, find, the pencil rearranges the bar, the cog manages workspaces |
| **Extra shortcut rows** | Each one has a `−` that removes it; its shortcuts move up to the row above |
| **Saved layouts** | One button per remembered pair of folders; `+` saves both panes as they are now |
| **Panes** | Drive list and free space, `U` (up), an editable path box, the file list (Name, Ext, Size, Date, Attr), and a summary line |
| **Centre strip** | `V`, Match (`=`), Quick folder (`↓`), Scratchpad (`T`), copy name (`P`), copy full path (`FP`), Find. Folders and programs can be dropped onto it. The pencil at the foot rearranges it. The strip is also the splitter: drag it to resize the panes |
| **Command line** | Runs in the active pane's folder. `cd <path>` moves the pane |
| **Function keys** | F3 View, F4 Edit, F5 Copy, F6 Move, F7 NewDir, F8 Delete, Alt+F4 Exit |

Long copies, moves, deletes, packs and unpacks show a small progress box in the bottom-right
corner after 0.4 seconds. It never takes the keyboard; only its own Cancel button stops the
operation. Several boxes stack upwards, and each can be dragged by its title.

## Keys

| Key | Action |
| --- | --- |
| `Tab` | Switch pane |
| `Enter` | Open folder or zip file, or launch file |
| `Backspace` | Delete a filter character, or go up a level |
| `Space` / `Insert` | Mark (Insert also moves down) |
| `Ctrl+A`, `Num *` | Mark all, invert marks |
| `Num +` / `Num -` | Mark / unmark by wildcard (`*.txt;*.log`) |
| `Esc` | Clear the filter, then the marks |
| *letters* | Filter the pane to names starting with them; the cursor goes to the newest folder |
| `F3` / `F4` | View (text or hex) / edit |
| `F5` / `F6` | Copy / move to the other pane |
| `Alt+F5` / `Alt+F9` | Pack into a zip file / unpack zip files |
| `Alt+F7` | Find files |
| `F2`, `Shift+F6` | Rename in place, with the name selected but not the extension |
| `F7` | New folder, named after the folder under the cursor |
| `F8` / `Delete` | Move to the Trash |
| `Shift+F8` / `Shift+Delete` | Delete permanently |
| `Alt+Enter` | Properties (the file manager's window) |
| `Alt+F1` / `Alt+F2` | Drive list for the left / right pane |
| `Ctrl+Left` / `Ctrl+Right` | Show the highlighted folder in the other pane |
| `Ctrl+U` / `Ctrl+R` | Swap panes / refresh both |
| `Ctrl+Shift+C` / `Ctrl+Shift+E` | Terminal / file manager in the active pane's folder |

## Mouse

| | |
|---|---|
| Double-click | Open a folder or zip file, or launch a file |
| Click, pause, click | Rename in place, with the caret where the second click landed |
| Right-click | Mark the row |
| `Ctrl`+click / `Shift`+click | Toggle one mark / mark a range |
| Drag to the other pane | Copy; with `Ctrl` held at the drop, move |
| Thumb buttons | Back goes up, forward goes into the highlighted folder |
| `Ctrl`+click a shortcut, layout or strip button | Its properties |

Shortcuts are made by dragging a folder, program or file onto a bar. Files dropped onto a
program's button are opened with that program.

## Zip files, scratchpad, multi-rename, find

These behave as described in the DAZ Commander README:

- **Zip files** can be entered like folders. You can copy out of them (asked once about
  overwriting, before anything is written), view or open files inside them, pack with
  Total Commander's options, and unpack with masks.
- **Scratchpad** (`T`): each pane can turn into a plain-text editor. Text that is typed or
  pasted is reduced to ISO 8859-1, so curly quotes, dashes and the like become plain
  equivalents.
- **Multi-rename tool**: masks with `[N] [E] [C] [d] [t] [P] [G]`, search and replace with
  regular expressions, a live preview, and undo.
- **Find files**: masks, text inside files, size and date limits. "Feed to listbox" shows
  the results in the pane.

## Other computers

The drive list offers the computers on your **Tailscale** network (`tailscale status --json`).
Picking one lists its shared folders. Shares are mounted through GVfs (`gio mount smb://…`),
and paths read `//100.x.y.z/Share/folder`. A login is asked for when needed, and "Remember
this login" stores it in the desktop's keyring. A Linux computer needs Samba to share
anything.

## Settings

`~/.config/lin-commander/settings.json`, or a `settings.json` beside the program to make it
portable. It holds the window, panes, theme, interface size, workspaces, shortcuts, layouts
and the centre strip. A corrupt file is kept as `settings.json.bad`, and the app starts with
defaults. Two keys have no button:

- `"editor"`: the program F4 uses. Empty means the first of gnome-text-editor, gedit, kate,
  mousepad and others that is installed.
- `"terminal"`: the program `Ctrl+Shift+C` opens. Empty means `$TERMINAL`, then the usual
  terminals.

The icon library for shortcut buttons is the `buttons/` folder. Drop an `.ico` or `.svg` in
and it appears in the picker. One-colour SVGs take the theme's text colour.

## Differences from DAZ Commander

| DAZ Commander (Windows) | Lin Commander |
|---|---|
| Recycle Bin | The desktop's Trash (XDG). A drive with no trash folder refuses to delete rather than unlinking |
| Windows shell copy engine, which asks about each clash | The app's own engine. Clashes are found first and asked about once (Overwrite / Cancel = only what is not there yet), as DAZ already did for zip files |
| Drive letters | `/`, your home folder, mounted volumes, then Tailscale computers |
| Attributes `rahs` | `r` read-only, `x` executable (or `a` archive for zip entries), `h` hidden (dot-file), `l` symlink (or `s` system) |
| `.exe` / `.lnk` shortcuts are icon-only | `.desktop` launchers, AppImages and executables are icon-only |
| `V:\` drive button | The V button goes to a folder you choose: `Ctrl`+click it and use Browse |
| Quick folder default `V:\zzzzzzz DOWNLOAD` | `~/Downloads` |
| Explorer, `cmd`, shell property sheet | The file manager, a terminal, and the file manager's properties window (through `org.freedesktop.FileManager1`; not every desktop has it) |
| Command line falls back to `cmd /k` | Falls back to running in a terminal that stays open |
| Credential Manager | The desktop keyring, through GVfs |
| Progress boxes are floating windows | Wayland does not let apps place windows, so the boxes float inside the main window, in the same corner |
| Interface scale is a WPF LayoutTransform | Every size is multiplied by the scale and re-applied. Same effect, nothing is magnified |
| Rename-in-place draws a stand-in caret inside the selected name | The caret is hidden while the name is selected; the keys behave the same |

## Tests

```sh
python3 -m unittest discover -s tests -t .
```

128 tests. The model layer (listing, sorting, multi-rename, plain text, search, zip read,
pack and unpack, copy/move/delete, network paths, settings) is tested without a display,
ported case by case from DAZ Commander's tests. `tests/test_gui_smoke.py` builds the real
window and drives copy, move, pack, unpack, delete, filtering, layouts, shortcuts, the
scratchpad and the keys. It is skipped when there is no display.

## Layout

```
lin_commander/
  models/   no widgets here, which is what makes it testable
    file_item, lister, settings, progress, plain_text, rename_engine,
    file_search, zip_folder, zip_packer, zip_unpacker, file_ops, network, shell
  views/
    window (menu, toolbar, layouts, panes), commands, center, file_panel,
    theme (palettes and styles), ui, icons, progress, reorder
    dialogs/  base (message, input), pack, unpack, search, viewer, login,
              layout, workspaces, shortcut, icon_picker, multirename, pickers
buttons/    the shortcut icon library
```

## Troubleshooting

**The window renders oddly.** The launcher asks GTK for OpenGL. The software renderer
always works:

```sh
GSK_RENDERER=cairo ./lin-commander
```
