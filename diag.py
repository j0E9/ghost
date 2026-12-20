import sys, time, subprocess
sys.path.insert(0, ".")
import tkinter as tk, system
from system import linux
r = tk.Tk(); r.withdraw()
def run(s):
    end = time.time() + s
    while time.time() < end: r.update(); time.sleep(.005)
def look(w):
    x, y, W, H = w.winfo_rootx(), w.winfo_rooty(), w.winfo_width(), w.winfo_height()
    return system.grab((x, y, x + W, y + H)).convert("L").getextrema()
def own(w):
    outer = linux._window(w.winfo_id()).query_tree().parent
    g = outer.get_geometry(); res = []
    for name, win in (("outer", outer), ("inner", linux._window(w.winfo_id()))):
        g = win.get_geometry()
        d = win.get_image(0, 0, g.width, g.height, 2, 0xffffffff).data
        res.append((name, g.depth, max(d[0::4]), max(d[1::4])))
    return res
layer = None
def attempt(name, top=False, over=True, through=False, styled=False, offscreen=False):
    w = tk.Toplevel(r); w.withdraw()
    if over: w.overrideredirect(True)
    if top: w.attributes("-topmost", True)
    w.configure(bg="#14161f"); tk.Label(w, text="hello there", fg="white", bg="#14161f").pack(); w.update_idletasks()
    w.geometry("+900+300")
    if offscreen: system.fade_window(w, 0)
    w.deiconify()
    if styled: system.style_window(w, through=through)
    run(.5)
    if offscreen: system.fade_window(w, 1); run(.5)
    a = look(w); w.lift(); run(.4)
    print(f"{name:28} screen {a} after lift {look(w)} own {own(w)}", flush=True)
    w.destroy(); run(.2)
print("composited", linux._composited())
attempt("managed", over=False)
attempt("override")
attempt("override topmost", top=True)
attempt("override styled", styled=True)
attempt("override through", styled=True, through=True)
attempt("override offscreen", offscreen=True)
ink = system.make_ink(r, 0, 0, 1600, 900)
attempt("with empty ink")
ink[1].create_line(10, 10, 50, 50, fill="#ff0000", width=3); run(.3)
attempt("with ink showing")
