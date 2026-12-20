import sys, time, os, subprocess
sys.path.insert(0, ".")
import tkinter as tk, system
from system import linux
from Xlib import X
p = subprocess.Popen([sys.executable, "-c", "import tkinter as tk\nr=tk.Tk(); r.geometry('500x300+100+100'); r.configure(bg='white'); r.mainloop()"]); time.sleep(2)
def names(wid):
    w = linux._window(wid); return hex(wid), linux.window_rect(wid), linux._property(w, "_NET_FRAME_EXTENTS"), linux._property(w, "_NET_WM_STATE"), system.window_pid(wid)
print("composited", linux._composited(), "supported", [a for a in ("_NET_CLIENT_LIST_STACKING", "_NET_CLIENT_LIST") if linux._property(linux._root(), a)])
for wid in linux._property(linux._root(), "_NET_CLIENT_LIST_STACKING"): print("  client", names(wid))
f = system.foreground(); print("foreground", f and names(f), "at", system.window_at(300, 250), "target", p.pid, flush=True)
r = tk.Tk(); r.withdraw()
def run(s):
    end = time.time() + s
    while time.time() < end: r.update(); time.sleep(.005)
def colour(x, y): return system.grab((x, y, x + 4, y + 4)).getpixel((1, 1))
ink, c = system.make_ink(r, 0, 0, 1600, 900)
c.create_line(200, 250, 400, 250, fill="#ff00ff", width=12); run(.6)
def state(): 
    a = ink.layer.win.get_attributes(); g = ink.layer.win.get_geometry(); return a.map_state, g.x, g.y, g.width, g.height, g.depth
print("line", colour(300, 248), state(), [hex(w.id) for w in linux._root().query_tree().children[-4:]], hex(ink.layer.win.id), flush=True)
c.create_line(200, 270, 400, 270, fill="#ff00ff", width=12); run(.6); print("second line", colour(300, 268), "first", colour(300, 248), flush=True)
ink.lift(); run(.4); print("lifted", colour(300, 268), flush=True)
ink.layer.win.unmap(); ink.layer.d.sync(); run(.3); ink.layer.win.map(); ink.layer.d.sync(); run(.4); print("mapped again", colour(300, 268), flush=True)
c.repaint((0, 0, 1600, 900)); run(.4); print("painted again", colour(300, 268), flush=True)
def test(name, w, h, shape=True, names=True):
    real = linux._pass_clicks
    if not shape: linux._pass_clicks = lambda *a: None
    l = linux._Layer(600, 100, w, h); linux._pass_clicks = real
    from PIL import Image
    l.show(True); time.sleep(.2); l.put(Image.new("RGBA", (w, h), (255, 0, 255, 255)), 0, 0); time.sleep(.5)
    print(name, colour(620, 120), flush=True); l.show(False); time.sleep(.2)
test("small layer", 200, 100); test("small, takes clicks", 200, 100, shape=False); test("nearly full", 1590, 890); 
p.kill(); os._exit(0)
