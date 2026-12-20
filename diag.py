import os, sys, time, subprocess, tempfile, glob
sys.path.insert(0, ".")
import tkinter as tk
T = r'''
import sys, tkinter as tk
r=tk.Tk(); r.geometry("500x300+100+100"); e=tk.Text(r); e.pack(); r.lift(); r.focus_force(); e.focus_set()
print("tk", r.tk.call("info","patchlevel"), flush=True)
e.bind("<Key>", lambda v: print("   KEY", repr(v.char), v.keysym, v.keycode, v.state, flush=True))
r.bind("<FocusIn>", lambda v: print("   focus in", v.widget, flush=True)); r.bind("<FocusOut>", lambda v: print("   focus out", v.widget, flush=True))
r.after(11000, lambda: (print("TEXT", repr(e.get("1.0","end")), flush=True), r.destroy())); r.mainloop()
'''
import system
if system.OS == "macOS":
    import Quartz as Q
    p = subprocess.Popen([sys.executable, "-c", T]); time.sleep(3)
    print("front", system.foreground(), p.pid, flush=True)
    def send(label, code, text=None, flags=None, tap=Q.kCGHIDEventTap, state=None, gap=0.0):
        print(label, flush=True)
        src = Q.CGEventSourceCreate(state) if state is not None else None
        for down in (True, False):
            ev = Q.CGEventCreateKeyboardEvent(src, code, down)
            if text: Q.CGEventKeyboardSetUnicodeString(ev, len(text), text)
            if flags is not None: Q.CGEventSetFlags(ev, flags)
            Q.CGEventPost(tap, ev); time.sleep(gap)
        time.sleep(.5)
    send("a: plain key code", 0)
    send("b: unicode, flags 0", 0, "b", 0)
    send("c: unicode, flags untouched", 0, "c")
    send("d: unicode, gap", 0, "d", 0, gap=.05)
    send("e: unicode, session tap", 0, "e", 0, tap=Q.kCGSessionEventTap)
    send("f: unicode, hid source", 0, "f", None, state=Q.kCGEventSourceStateHIDSystemState)
    send("g: unicode, code 49", 49, "g", 0)
    send("h: unicode, code 200", 200, "h", 0)
    system.char("i"); time.sleep(.5); system.key("j", True); system.key("j", False); time.sleep(.5)
    p.wait()
else:
    from system import linux
    def focus():
        f = linux._x().get_input_focus().focus
        return f if isinstance(f, int) else hex(f.id)
    p = subprocess.Popen([sys.executable, "-c", T]); time.sleep(2)
    r = tk.Tk(); r.withdraw()
    w = tk.Toplevel(r); system.float_window(w, True); w.attributes("-topmost", True); w.attributes("-alpha", 0.0); e = tk.Entry(w); e.pack(); w.geometry("+700+100"); w.deiconify(); system.style_window(w, focusable=True)
    def run(s):
        end = time.time() + s
        while time.time() < end: r.update(); time.sleep(.005)
    outer = linux._window(w.winfo_id()).query_tree().parent
    print("inner", hex(w.winfo_id()), "outer", hex(outer.id), "focus before", focus(), flush=True)
    for label, act in [("focus_force", lambda: (w.focus_force(), e.focus_set())), ("entry force", e.focus_force),
                       ("xlib outer", lambda: (outer.set_input_focus(2, 0), linux._x().sync(), e.focus_set())),
                       ("xlib inner", lambda: (linux._window(w.winfo_id()).set_input_focus(2, 0), linux._x().sync(), e.focus_set()))]:
        act(); run(.5); before = focus(); system.char("z"); run(.4)
        print(label, "| X focus", before, "| tk focus", r.focus_get(), "| entry", repr(e.get()), flush=True)
    r.destroy(); p.wait()
    for f in glob.glob("pictures/*start*") + glob.glob("pictures/*logo*"):
        for grow in ("100", "200"):
            subprocess.run(["python", "-c", f"from PIL import Image; i=Image.open({f!r}).convert('L'); i.resize((i.width*{int(grow)//100},i.height*{int(grow)//100}),3).save('/tmp/x.png')"])
            for psm in ("3", "11", "12", "6"):
                out = subprocess.run(["tesseract", "/tmp/x.png", "stdout", "--psm", psm, "tsv"], capture_output=True, text=True).stdout
                words = [(c[11], c[10][:4]) for c in (l.split("\t") for l in out.splitlines()) if len(c) > 11 and c[11].strip()]
                print(f, grow, psm, [x for x in words if "4" in x[0] and "8" in x[0] or "TARG" in x[0]], len(words), flush=True)
