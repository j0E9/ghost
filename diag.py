import os, sys, time, subprocess
sys.path.insert(0, ".")
import tkinter as tk, system, AppKit
T = "import tkinter as tk\nr=tk.Tk(); r.geometry('400x200+50+80'); r.lift(); r.focus_force(); r.mainloop()"
p = subprocess.Popen([sys.executable, "-c", T]); time.sleep(3)
root = tk.Tk(); root.withdraw(); system.prepare(root)
app = AppKit.NSApplication.sharedApplication()
def run(s):
    end = time.time() + s
    while time.time() < end: root.update(); time.sleep(.004)
def front():
    f = AppKit.NSWorkspace.sharedWorkspace().frontmostApplication(); return "target" if f.processIdentifier() == p.pid else "GHOST" if f.processIdentifier() == os.getpid() else str(f.localizedName())
def click(x, y):
    system.set_cursor(x, y); run(.15); system.button("left", True); run(.08); system.button("left", False); run(.5)
def native(w): return next(n for n in app.windows() if n.title() == f"ghost{w.winfo_id()}")
def tkwin(style):
    w = tk.Toplevel(root); w.withdraw()
    if style: w.tk.call("::tk::unsupported::MacWindowStyle", "style", w, *style)
    w.overrideredirect(True)
    hits = []; b = tk.Label(w, text="click me", bg="orange", width=12, height=3); b.pack(); b.bind("<ButtonRelease-1>", lambda e: hits.append(1))
    w.geometry("+600+300"); w.deiconify(); system.style_window(w); run(.4)
    return w, hits, lambda: (w.winfo_rootx() + 40, w.winfo_rooty() + 20)
def trial(name, style=None, policy=2, mask=False):
    try:
        out, ok = [], 0
        for i in range(5):
            app.setActivationPolicy_(policy); system.focus((p.pid, 0)); run(.6)
            w, hits, at = tkwin(style); app.setActivationPolicy_(policy); n = native(w)
            if mask: n.setStyleMask_(n.styleMask() | 128)
            shown = front(); click(*at()); a = front(), bool(app.isActive()), len(hits)
            system.focus((p.pid, 0)); run(1); b = front(), bool(app.isActive())
            out.append((shown, a, b)); info = n.className(), n.styleMask(); w.destroy(); run(.2)
        print(name, info, flush=True)
        for o in out: print("    ", o, flush=True)
    except Exception as e: print(name, "failed", repr(e)[:200], flush=True)
trial("now", ("help", "noActivates"))
trial("now, accessory", ("help", "noActivates"), policy=1)
trial("utility nonActivating", ("utility", "nonActivating"))
trial("utility nonActivating, accessory", ("utility", "nonActivating"), policy=1)
trial("floating nonActivating", ("floating", "nonActivating"))
trial("plain nonActivating", ("plain", "nonActivating"))
class P(AppKit.NSPanel):
    def canBecomeKeyWindow(self): return False
class V(AppKit.NSView):
    def acceptsFirstMouse_(self, e): return True
    def mouseDown_(self, e): V.hits.append(1)
for policy in (2, 1):
    print("own panel, policy", policy, flush=True)
    for i in range(5):
        app.setActivationPolicy_(policy); system.focus((p.pid, 0)); run(.6); V.hits = []
        w = P.alloc().initWithContentRect_styleMask_backing_defer_(system.NSMakeRect(600, 300, 120, 60), 128, 2, False)
        w.setReleasedWhenClosed_(False); w.setLevel_(1001); w.setHidesOnDeactivate_(False); v = V.alloc().initWithFrame_(system.NSMakeRect(0, 0, 120, 60)); w.setContentView_(v); w.orderFrontRegardless(); run(.3)
        h = system.virtual_screen()[3]; click(650, h - 330); print("    ", front(), bool(app.isActive()), len(V.hits), flush=True); w.close()
p.kill()
