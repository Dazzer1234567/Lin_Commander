import os, sys, shutil, tempfile, traceback
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
HERE = tempfile.mkdtemp()
os.environ["XDG_CONFIG_HOME"] = tempfile.mkdtemp(dir=HERE)
import lin_commander
from gi.repository import GLib, Gtk, Gdk
from lin_commander.app import LinCommanderApp
from lin_commander.views.dialogs import base as dialogs
root = tempfile.mkdtemp(dir=HERE); L = os.path.join(root, "L"); os.makedirs(os.path.join(L, "zdir"))
for n in ("apple.txt", "avocado.txt", "banana.txt"): open(os.path.join(L, n), "w").write("x")
asked = []
dialogs.ask = lambda owner, title, prompt, initial="", select_length=-1: (asked.append((title, initial)), None)[1]
app = LinCommanderApp(L, L)
def check(n, ok): print(("PASS " if ok else "FAIL ") + n)
def go():
    try:
        w = app.window; p = w.left; w.set_active(p); p.focus_list()
        N = Gdk.ModifierType(0); C = Gdk.ModifierType.CONTROL_MASK
        key = lambda k, s=N: p._list_key(None, k, 0, s)
        cur = lambda: p.cursor_item.file_name if p.cursor_item else None
        key(Gdk.KEY_a); check("type filter a", sorted(i.file_name for i in p.visible_items() if not i.is_parent) == ["apple.txt", "avocado.txt"])
        key(Gdk.KEY_BackSpace); check("backspace drops filter char", p._filter == "")
        p._select_item(next(i for i in p.visible_items() if i.file_name == "banana.txt"))
        key(Gdk.KEY_space); check("space marks", p.cursor_item.marked and cur() == "banana.txt")
        key(Gdk.KEY_Insert); check("insert unmarks and moves", not next(i for i in p.visible_items() if i.file_name=="banana.txt").marked)
        key(Gdk.KEY_a, C); check("ctrl+a marks all", all(i.marked for i in p.visible_items() if not i.is_parent))
        key(Gdk.KEY_KP_Multiply); check("* inverts", not any(i.marked for i in p.visible_items()))
        key(Gdk.KEY_Escape)
        p._select_item(next(i for i in p.visible_items() if i.file_name == "zdir"))
        w._key_pressed(None, Gdk.KEY_F7, 0, N); check("F7 asks with folder name", asked and asked[-1] == ("New folder", "zdir"))
        key(Gdk.KEY_Return); check("enter goes in", p.current_path.endswith("/zdir"))
        key(Gdk.KEY_BackSpace); check("backspace goes up, cursor on folder", p.current_path == L and cur() == "zdir")
        before = w.settings.ui_scale
        w._key_pressed(None, Gdk.KEY_plus, 0, C); check("ctrl+ bigger", w.settings.ui_scale == 1.25)
        w._key_pressed(None, Gdk.KEY_0, 0, C); check("ctrl+0 resets", w.settings.ui_scale == 1.0)
        w._key_pressed(None, Gdk.KEY_h, 0, C); check("ctrl+h hidden", p.show_hidden)
        w._key_pressed(None, Gdk.KEY_Tab, 0, N); check("tab switches", w.active is w.right)
    except Exception: traceback.print_exc()
    app.quit(); return False
GLib.timeout_add(1200, go)
app.run([sys.argv[0]]); shutil.rmtree(root)
