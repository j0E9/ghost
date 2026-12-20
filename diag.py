import sys, time, os, subprocess
sys.path.insert(0, ".")
which = sys.argv[1]
import tkinter as tk, system
from system import linux
if which == "cut": linux._composited = lambda: False
import ghost
ghost.Listener.start = lambda self: None
print("==", which, "composited at start", linux._composited(), flush=True)
app = ghost.Ghost(); d = app.dock
def run(s):
    end = time.time() + s
    while time.time() < end: app.root.update(); time.sleep(.004)
def look():
    x0, y0, x1, y1 = d.body_box(d.w.value, d.h.value)
    box = [int(v) for v in (d.x + x0, d.y + y0, d.x + x0 + 60, d.y + y1)]
    return len(system.grab(box).getcolors(100000))
def own():
    l = d.surface.layer; g = l.win.get_geometry(); a = l.win.get_attributes()
    img = l.win.get_image(0, 0, g.width, g.height, 2, 0xffffffff).data
    return dict(cut=l.cut, mapped=a.map_state, at=(g.x, g.y, g.width, g.height, g.depth), biggest=max(img))
run(2); print("waking", look(), own(), "composited now", linux._composited(), flush=True)
run(4); print("rest", look(), flush=True)
app.surface.create_line(300, 600, 500, 600, fill="#ff00ff", width=12); run(.6)
print("line", system.grab((400, 600, 402, 602)).getpixel((0, 0)), flush=True)
app.surface.create_line(300, 640, 500, 640, fill="#ff00ff", width=12); run(.6)
print("line 2", system.grab((400, 640, 402, 642)).getpixel((0, 0)), flush=True)
l = d.surface.layer
l.win.unmap(); l.d.sync(); run(.3); l.win.map(); l.d.sync(); d.last_frame = None; run(.6); print("dock mapped again", look(), flush=True)
os._exit(0)
