import os, sys, shutil, tempfile, traceback
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
HERE = tempfile.mkdtemp()
os.environ["XDG_CONFIG_HOME"] = tempfile.mkdtemp(dir=HERE)
import lin_commander
from gi.repository import GLib, Gtk
from lin_commander.app import LinCommanderApp
from lin_commander.views.dialogs import base as dialogs, pack as pack_dialog, unpack as unpack_dialog
from lin_commander.models.zip_packer import PackOptions
from lin_commander.models.zip_unpacker import UnpackOptions

root = tempfile.mkdtemp(dir=HERE)
L, R = os.path.join(root, "L"), os.path.join(root, "R")
os.makedirs(os.path.join(L, "folder")); os.makedirs(R)
for n in ("a.txt", "b.txt"): open(os.path.join(L, n), "w").write(n * 100)
open(os.path.join(L, "folder", "inner.txt"), "w").write("inner")

answers = {}
dialogs.ask = lambda owner, title, prompt, initial="", select_length=-1: answers.get(title, initial)
dialogs.confirm = lambda *a, **k: True
warnings = []
dialogs.warn = lambda owner, msg, title="": warnings.append(msg)
pack_dialog.ask = lambda owner, items, folder, name: pack_dialog.PackRequest(os.path.join(folder, name + ".zip"), PackOptions())
unpack_dialog.ask = lambda owner, prompt, folder: unpack_dialog.UnpackRequest(os.path.join(folder, "out"), UnpackOptions())

app = LinCommanderApp(L, R)
results = []
def check(name, ok):
    results.append((name, ok)); print(("PASS " if ok else "FAIL ") + name)

def steps():
    w = app.window
    left, right = w.left, w.right
    def wait(ms, then):
        GLib.timeout_add(ms, lambda: (then(), False)[1])
    def s1():
        w.set_active(left)
        left.mark_names(["a.txt", "folder"])
        w.do_transfer(False)
        wait(800, s2)
    def s2():
        check("copy file", os.path.isfile(os.path.join(R, "a.txt")))
        check("copy folder", os.path.isfile(os.path.join(R, "folder", "inner.txt")))
        check("other pane lists copies", {"a.txt","folder"} <= {i.file_name for i in right.visible_items()})
        left.mark_all(False)
        left._select_item(next(i for i in left.visible_items() if i.file_name == "b.txt"))
        answers["Move"] = os.path.join(R, "moved.txt")
        w.set_active(left); w.do_transfer(True)
        wait(800, s3)
    def s3():
        check("move+rename", os.path.isfile(os.path.join(R, "moved.txt")) and not os.path.exists(os.path.join(L, "b.txt")))
        answers["New folder"] = "made/deep"
        w.set_active(left); w.do_new_folder()
        check("new folder", os.path.isdir(os.path.join(L, "made", "deep")))
        left._select_item(next(i for i in left.visible_items() if i.file_name == "a.txt"))
        w.do_pack()
        wait(1000, s4)
    def s4():
        z = os.path.join(R, "a.zip")
        check("pack", os.path.isfile(z))
        w.set_active(right); right.refresh("a.zip")
        right._select_item(next(i for i in right.visible_items() if i.file_name == "a.zip"))
        w.do_unpack()
        wait(1000, s5)
    def s5():
        check("unpack", os.path.isfile(os.path.join(L, "out", "a.txt")))
        ok = right.navigate(os.path.join(R, "a.zip"))
        check("browse into zip", ok and right.in_archive and any(i.file_name == "a.txt" for i in right.visible_items()))
        right.go_up()
        check("up out of zip", right.current_path == R)
        right._select_item(next(i for i in right.visible_items() if i.file_name == "moved.txt"))
        w.set_active(right); w.do_delete(False)
        wait(800, s6)
    def s6():
        check("delete permanent", not os.path.exists(os.path.join(R, "moved.txt")))
        right._filter = "fo"; right._apply_filter()
        check("type to filter", [i.file_name for i in right.visible_items() if not i.is_parent] == ["folder"])
        right._clear_filter()
        w.swap_panels()
        check("swap", w.left.current_path == R and w.right.current_path == L)
        w._add_layout_noninteractive = None
        from lin_commander.views.dialogs import layout as ld
        ld.show = lambda owner, layout, is_new, preview=None: (preview and preview("Test", 200), "saved")[1]
        w._add_layout()
        check("layout saved", len(w.current_workspace.layouts) == 1)
        w._add_shortcuts(w.current_workspace, 0, [L])
        check("shortcut added", len(w.current_workspace.buttons) == 1)
        w.active.show_scratchpad(True)
        buf = w.active.scratchpad.get_buffer()
        buf.insert(buf.get_end_iter(), "“Quoted” — café …")
        txt = buf.get_text(buf.get_start_iter(), buf.get_end_iter(), False)
        check("scratchpad cleans", txt == '"Quoted" - café ...')
        w.active.show_scratchpad(False)
        w.apply_ui_scale(1.5); w.apply_ui_scale(1.0)
        print("warnings:", warnings)
        app.quit()
    try: s1()
    except Exception: traceback.print_exc(); app.quit()
    return False

GLib.timeout_add(1200, steps)
app.run([sys.argv[0]])
shutil.rmtree(root)
print("failed:", [n for n, ok in results if not ok])
