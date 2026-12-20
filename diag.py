import os, sys, time, subprocess
sys.path.insert(0, ".")
import tkinter as tk
T = r'''
import tkinter as tk
r=tk.Tk(); r.geometry("500x300+100+100"); e=tk.Text(r); e.pack(); r.lift(); r.focus_force(); e.focus_set()
e.bind("<Key>", lambda v: print("      target got", repr(v.char), v.keysym, v.state, flush=True))
print("Text bindings", [b for b in r.bind_class("Text") if "Up" in b or "Home" in b], flush=True)
r.mainloop()
'''
import system, AppKit
p = subprocess.Popen([sys.executable, "-c", T]); time.sleep(3)
root = tk.Tk(); root.withdraw(); system.prepare(root)
app = AppKit.NSApplication.sharedApplication()
def run(s):
    end = time.time() + s
    while time.time() < end: root.update(); time.sleep(.005)
def back(): app.setActivationPolicy_(2); run(.2); system.focus((p.pid, 0)); run(.5)
def attempt(name, style, order):
    back()
    w = tk.Toplevel(root); w.withdraw(); style(w); w.geometry("300x60+300+300"); e = tk.Entry(w); e.pack()
    w.attributes("-topmost", True)
    w.deiconify(); system.style_window(w, focusable=True)
    for _ in range(6):
        order(w, e); run(.08)
    run(.4)
    title = f"ghost{w.winfo_id()}"
    for nw in app.windows():
        if nw.title() == title:
            print(name, "| can key", nw.canBecomeKeyWindow(), "is key", nw.isKeyWindow(), "mask", nw.styleMask(), "class", nw.className(), end=" ")
    front = AppKit.NSWorkspace.sharedWorkspace().frontmostApplication().processIdentifier()
    for c in "hey": system.char(c); run(.1)
    run(.3)
    print("| active", app.isActive(), "policy", app.activationPolicy(), "front is me", front == os.getpid(), "tk focus", root.focus_get(), "entry", repr(e.get()), flush=True)
    w.destroy()
force = lambda w, e: (w.focus_force(), e.focus_set())
def key(w, e):
    for nw in app.windows():
        if nw.title() == f"ghost{w.winfo_id()}": nw.makeKeyAndOrderFront_(None)
    force(w, e)
def activate(w, e): app.activateIgnoringOtherApps_(True); key(w, e)
def current(w, e): AppKit.NSRunningApplication.currentApplication().activateWithOptions_(3); key(w, e)
over = lambda w: w.overrideredirect(True)
def plain(w): w.tk.call("::tk::unsupported::MacWindowStyle", "style", w, "plain", "none")
def both(w): plain(w); w.overrideredirect(True)
for sn, s in (("normal", lambda w: None), ("override", over), ("plain", plain), ("plain+override", both)):
    for on, o in (("force", force), ("key", key), ("activate", activate), ("current", current)):
        attempt(f"{sn}/{on}", s, o)
back(); system.key("super", True); system.key("up", True); system.key("up", False); system.key("super", False); run(.5)
p.kill()
