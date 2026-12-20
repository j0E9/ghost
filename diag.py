import os, sys, time, subprocess, queue
sys.path.insert(0, ".")
import tkinter as tk
T = r'''
import sys, tkinter as tk
r=tk.Tk(); r.geometry("500x300+100+100"); e=tk.Text(r); e.pack(); r.lift(); r.focus_force(); e.focus_set()
e.bind("<Key>", lambda v: print("      got", repr(v.char), flush=True))
r.bind("<FocusIn>", lambda v: print("      focus in", v.widget, flush=True)); r.bind("<FocusOut>", lambda v: print("      focus out", v.widget, flush=True))
r.mainloop()
'''
import system, AppKit, Quartz as Q, ApplicationServices as AX
root = None
def run(s):
    end = time.time() + s
    while time.time() < end:
        if root: root.update()
        time.sleep(.005)
def check(label):
    run(.6)
    err, f = AX.AXUIElementCopyAttributeValue(AX.AXUIElementCreateSystemWide(), "AXFocusedApplication", None)
    pid = AX.AXUIElementGetPid(f, None)[1] if f else err
    front = AppKit.NSWorkspace.sharedWorkspace().frontmostApplication()
    print(f"{label} | focused app {pid} front {front and front.processIdentifier()} target {p.pid} me {os.getpid()}", flush=True)
    system.char("x"); run(.4); system.key("k", True); system.key("k", False); run(.4)
p = subprocess.Popen([sys.executable, "-c", T]); time.sleep(3)
check("1 nothing")

import objc
root = tk.Tk(); root.withdraw(); system.prepare(root); check("0 base")
print("tk", root.tk.call("info", "patchlevel"), type(AppKit.NSApplication.sharedApplication()), flush=True)
app = AppKit.NSApplication.sharedApplication()
def front():
    run(.4); f = AppKit.NSWorkspace.sharedWorkspace().frontmostApplication(); return "GHOST" if f.processIdentifier() == os.getpid() else "target"
def back(): run(.2); system.focus((p.pid, 0)); run(.5)
def steps(name, before=lambda: None, after=lambda: None):
    print("==", name, flush=True)
    back(); before()
    n = tk.Toplevel(root); print("toplevel", front(), flush=True); back()
    system.float_window(n); print("float", front(), flush=True); back()
    tk.Label(n, text="hi").pack(); n.geometry("+300+300"); n.update_idletasks(); print("build", front(), flush=True); back()
    n.deiconify(); print("deiconify", front(), flush=True); back()
    n.attributes("-topmost", True); n.attributes("-alpha", .9); print("attributes", front(), flush=True); back()
    n.lift(); print("lift", front(), flush=True); back()
    n.geometry("+310+300"); n.update_idletasks(); print("move", front(), flush=True); back()
    print("visible", [bool(w.isVisible()) for w in app.windows()], "occlusion", [w.occlusionState() for w in app.windows()], flush=True)
    n.destroy(); print("destroy", front(), flush=True); back()
    after()
steps("as it is")
steps("prohibited", lambda: app.setActivationPolicy_(2), lambda: app.setActivationPolicy_(1))
allowed = [False]
cls = type(app); calls = []
orig = cls.instanceMethodForSelector_(b"activateIgnoringOtherApps:")
def activateIgnoringOtherApps_(self, flag):
    calls.append(flag)
    if allowed[0]:
        AppKit.NSRunningApplication.currentApplication().activateWithOptions_(2)
try:
    objc.classAddMethods(cls, [activateIgnoringOtherApps_])
    steps("guarded"); print("calls", len(calls), flush=True)
except Exception as e: print("guard failed", repr(e), flush=True)
p.kill()
