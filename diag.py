import sys, time, os
sys.path.insert(0, ".")
which = sys.argv[1]
import tkinter as tk, system
from system import linux
import ghost
ghost.Listener.start = lambda self: None
if which == "nolift":
    ghost.Dock.lift = lambda self: None
if which == "nofade":
    system.fade_window = lambda w, o: None
if which == "nothrough":
    linux._pass_clicks = lambda w, b: None
if which == "cut":
    linux._composited = lambda: False
app = ghost.Ghost()
def run(s):
    end = time.time() + s
    while time.time() < end: app.root.update(); time.sleep(.004)
def look(w):
    x, y, W, H = w.winfo_rootx(), w.winfo_rooty(), w.winfo_width(), w.winfo_height()
    return (x, y, W, H), system.grab((x, y, x + W, y + H)).convert("L").getextrema()
def tree():
    found = []
    for c in linux._root().query_tree().children[-7:]:
        g, a = c.get_geometry(), c.get_attributes()
        if a.map_state: found.append((hex(c.id), g.x, g.y, g.width, g.height, g.depth, c.get_wm_name()))
    return found
run(1.5); print(which, "waking", look(app.dock.content), flush=True)
app.open_question("Send the test message?", print); run(2)
w = app.dock.content
outer = linux._window(w.winfo_id()).query_tree().parent; g = outer.get_geometry()
print(which, "question", look(w), "own", max(outer.get_image(0, 0, g.width, g.height, 2, 0xffffffff).data), flush=True)
print("   tree", tree(), flush=True)
w.geometry("+200+200"); run(.6); print("   moved away", look(w), flush=True)
t = tk.Toplevel(app.root); t.overrideredirect(True); t.geometry("+900+200"); tk.Label(t, text="plain", bg="white").pack(); run(.6); print("   new plain window", look(t), flush=True)
os._exit(0)
