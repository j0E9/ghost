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
q = queue.Queue(); h = system.Hotkeys(q, {"X": "stop"}); check("2 hotkeys")
h.stop(); check("3 hotkeys stopped")
root = tk.Tk(); root.withdraw(); check("4 tk")
system.prepare(root); check("5 prepare")
system.focus((p.pid, 0)); check("6 focus target")
ink = system.make_ink(root, *system.virtual_screen()); check("7 ink")
c = tk.Toplevel(root); system.float_window(c, focusable=True); check("8 catch")
system.focus((p.pid, 0)); check("9 focus target")
s = system.Surface(root, 200, 100, *[lambda e: None] * 3); check("10 surface")
n = tk.Toplevel(root); system.float_window(n); tk.Label(n, text="hi").pack(); n.deiconify(); system.style_window(n, through=True); check("11 note")
system.focus((p.pid, 0)); check("12 focus target")
h = system.Hotkeys(q, {"X": "stop"}); check("13 hotkeys again")
p.kill()
