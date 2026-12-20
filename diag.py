import os, sys, time, subprocess
sys.path.insert(0, ".")
which = sys.argv[1]
import tkinter as tk, system, AppKit
from system import mac
import ghost
ghost.Listener.start = lambda self: None
T = "import tkinter as tk\nr=tk.Tk(); r.geometry('400x200+50+80'); r.lift(); r.focus_force(); r.mainloop()"
app = ghost.Ghost(); ns = AppKit.NSApplication.sharedApplication()
p = subprocess.Popen([sys.executable, "-c", T])
def front():
    f = AppKit.NSWorkspace.sharedWorkspace().frontmostApplication()
    return "none" if not f else "target" if f.processIdentifier() == p.pid else "GHOST" if f.processIdentifier() == os.getpid() else f"{f.localizedName()}({f.processIdentifier()})"
log = []; t0 = time.time()
def run(s):
    end = time.time() + s
    while time.time() < end:
        app.root.update(); time.sleep(.004)
        now = front(), bool(ns.isActive()), int(ns.activationPolicy())
        if not log or log[-1][1:] != now: log.append((round(time.time() - t0, 2), *now))
run(3)
real = mac.focus
if which == "policy-first":
    def focus(w):
        ns.setActivationPolicy_(2); real(w)
    mac.focus = system.focus = focus
if which == "deactivate":
    def focus(w):
        ns.deactivate(); real(w)
    mac.focus = system.focus = focus
bad = 0
for i in range(12):
    log.clear(); t0 = time.time()
    app.open_prompt(); want = app.user_window; run(1)
    log.append("close"); app.close_prompt(); run(.4 if i % 2 else 1.4)
    log.append("note"); app.flash("Working", 500); run(1.6)
    good = front() == "target" and want and want[0] == p.pid
    if not good:
        bad += 1; print("   bad", i, "user_window", want, "target", p.pid, log, flush=True)
        ns.setActivationPolicy_(2); real((p.pid, 0)); run(1.5); print("   after a plain focus", front(), flush=True)
        if front() != "target":
            p.kill(); p = subprocess.Popen([sys.executable, "-c", T]); run(3); print("   new target", front(), flush=True)
    elif i < 2: print("   ok", log, flush=True)
print("==", which, "bad", bad, "of 12", flush=True)
p.kill(); os._exit(0)
