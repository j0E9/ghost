import sys, time, os
sys.path.insert(0, ".")
which = sys.argv[1]
import tkinter as tk, system
from system import linux
import ghost
ghost.Listener.start = lambda self: None
if which == "notop":
    real = tk.Toplevel.attributes
    tk.Toplevel.attributes = lambda self, *a: None if a[0] == "-topmost" else real(self, *a)
if which == "nohole":
    linux.Surface.make_room = lambda self, *a: None
app = ghost.Ghost()
def run(s):
    end = time.time() + s
    while time.time() < end: app.root.update(); time.sleep(.004)
def look(w):
    x, y, W, H = w.winfo_rootx(), w.winfo_rooty(), w.winfo_width(), w.winfo_height()
    return (x, y, W, H), system.grab((x, y, x + W, y + H)).convert("L").getextrema()
run(1.5)
app.open_question("Send the test message?", print); run(2)
w = app.dock.content; d = app.dock
print(which, "question", look(w), flush=True)
if which == "steps":
    paint = d.surface.paint
    d.surface.paint = lambda *a: None; run(.7); print("  dock frozen", look(w), flush=True)
    w.configure(bg="#203040"); run(.5); print("  content redrawn", look(w), flush=True)
    d.surface.paint = paint; run(.7); print("  dock moving again", look(w), flush=True)
    d.surface.layer.win.unmap(); d.surface.layer.d.sync(); run(.5); print("  dock unmapped", look(w), flush=True)
    d.surface.layer.win.map(); d.surface.layer.d.sync(); run(.5); print("  dock mapped (above)", look(w), flush=True)
    w.lift(); run(.5); print("  content lifted", look(w), flush=True)
    app.ink.layer.win.unmap(); app.ink.layer.d.sync(); run(.5); print("  ink unmapped", look(w), flush=True)
    x, y = w.winfo_rootx(), w.winfo_rooty()
    for dy in (10, 200, 400, 600):
        w.geometry(f"+{x}+{y-dy}"); run(.5); print("  moved up", dy, look(w), flush=True)
    w.geometry(f"+{x}+{y}"); run(.5); print("  moved back", look(w), flush=True)
os._exit(0)
