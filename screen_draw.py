"""
screen_draw.py - Ghost's on-screen overlay layer (also runs alone for mouse drawing).

No whiteboard / no visible window: strokes float over whatever apps are open.
How it works:
  * An invisible, click-through, always-on-top layer shows your strokes.
  * When drawing mode is ON, a nearly invisible (alpha ~1%) layer catches the
    mouse so your clicks draw instead of hitting the apps underneath.
  * When drawing mode is OFF, that catcher is hidden and you use your PC
    normally while the drawings stay on screen.

Global hotkeys (work from any app):
  Ctrl+Alt+D   toggle drawing mode
  Ctrl+Alt+Z   undo last stroke
  Ctrl+Alt+C   clear everything
  Ctrl+Alt+Q   quit

While drawing mode is ON:
  Left-drag    draw
  Right-click  leave drawing mode
  1..7         colour (red, yellow, green, cyan, blue, magenta, white)
  + / -        thicker / thinner pen
  Z / C        undo / clear
  Esc          leave drawing mode

Needs only Python 3 on Windows (tkinter + ctypes are built in).
"""

import ctypes
import queue
import threading
import tkinter as tk
from ctypes import wintypes

user32 = ctypes.windll.user32

# Use real pixels on high-DPI screens so the overlay lines up with the mouse.
try:
    ctypes.windll.shcore.SetProcessDpiAwareness(2)
except Exception:
    try:
        user32.SetProcessDPIAware()
    except Exception:
        pass

KEY = "#010101"  # this colour becomes fully transparent
COLORS = ["#ff3b30", "#ffcc00", "#34c759", "#32ade6", "#0a60ff", "#ff2dff", "#ffffff"]

# ---- Win32 helpers -------------------------------------------------------
GWL_EXSTYLE = -20
WS_EX_LAYERED = 0x00080000
WS_EX_TRANSPARENT = 0x00000020
WS_EX_TOOLWINDOW = 0x00000080  # keep it out of Alt+Tab / taskbar
WS_EX_NOACTIVATE = 0x08000000

MOD_ALT, MOD_CONTROL, MOD_NOREPEAT = 0x1, 0x2, 0x4000
WM_HOTKEY = 0x0312

user32.GetWindowLongW.restype = ctypes.c_long
user32.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
user32.SetWindowLongW.restype = ctypes.c_long
user32.SetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_long]
user32.GetParent.restype = wintypes.HWND
user32.GetParent.argtypes = [wintypes.HWND]


def hwnd_of(win):
    win.update_idletasks()
    return user32.GetParent(win.winfo_id())


def add_exstyle(win, flags):
    h = hwnd_of(win)
    user32.SetWindowLongW(h, GWL_EXSTYLE, user32.GetWindowLongW(h, GWL_EXSTYLE) | flags)


def remove_exstyle(win, flags):
    h = hwnd_of(win)
    user32.SetWindowLongW(h, GWL_EXSTYLE, user32.GetWindowLongW(h, GWL_EXSTYLE) & ~flags)


def virtual_screen():
    # Covers all monitors.
    return (user32.GetSystemMetrics(76), user32.GetSystemMetrics(77),
            user32.GetSystemMetrics(78), user32.GetSystemMetrics(79))


def hotkey_thread(out_q, stop_evt, hotkeys):
    for i, (letter, name) in enumerate(hotkeys.items(), 1):
        if not user32.RegisterHotKey(None, i, MOD_CONTROL | MOD_ALT | MOD_NOREPEAT, ord(letter)):
            out_q.put(("warn", f"Ctrl+Alt+{letter} is taken by another app"))
            out_q.put(("hotkey_taken", name))
    names = dict(enumerate(hotkeys.values(), 1))
    msg = wintypes.MSG()
    while not stop_evt.is_set() and user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
        if msg.message == WM_HOTKEY:
            out_q.put((names.get(msg.wParam, ""), None))
    for i in names:
        user32.UnregisterHotKey(None, i)


# ---- App -----------------------------------------------------------------
class ScreenDraw:
    HOTKEYS = {"D": "toggle", "Z": "undo", "C": "clear", "Q": "quit"}

    def __init__(self):
        self.x0, self.y0, self.w, self.h = virtual_screen()
        geo = f"{self.w}x{self.h}+{self.x0}+{self.y0}"

        user32.GetForegroundWindow.restype = wintypes.HWND
        user32.SetForegroundWindow.argtypes = [wintypes.HWND]
        in_use = user32.GetForegroundWindow()

        self.root = tk.Tk()
        self.root.withdraw()

        # Layer 1: shows the ink. Transparent + click-through.
        self.ink = tk.Toplevel(self.root)
        self.ink.overrideredirect(True)
        self.ink.geometry(geo)
        self.ink.configure(bg=KEY)
        self.ink.attributes("-topmost", True)
        self.ink.attributes("-transparentcolor", KEY)
        self.surface = tk.Canvas(self.ink, bg=KEY, highlightthickness=0,
                                 width=self.w, height=self.h)
        self.surface.pack(fill="both", expand=True)
        add_exstyle(self.ink, WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE)

        # Layer 2: almost invisible mouse catcher, only shown in drawing mode.
        self.catch = tk.Toplevel(self.root)
        self.catch.overrideredirect(True)
        self.catch.geometry(geo)
        self.catch.configure(bg="black", cursor="pencil")
        self.catch.attributes("-topmost", True)
        self.catch.attributes("-alpha", 0.01)
        add_exstyle(self.catch, WS_EX_TOOLWINDOW)
        self.catch.withdraw()
        if in_use:  # creating the layers took the keyboard; give it back
            user32.SetForegroundWindow(in_use)

        self.color_i = 0
        self.size = 5
        self.drawing = False
        self.strokes = []      # list of canvas tags, one per stroke
        self.cur = None
        self.last = None
        self.stroke_n = 0
        self.hud = None

        c = self.catch
        c.bind("<ButtonPress-1>", self.on_down)
        c.bind("<B1-Motion>", self.on_move)
        c.bind("<ButtonRelease-1>", self.on_up)
        c.bind("<Button-3>", lambda e: self.set_mode(False))
        c.bind("<Escape>", lambda e: self.set_mode(False))
        c.bind("<Key>", self.on_key)

        self.q = queue.Queue()
        self.stop = threading.Event()
        self.hk = threading.Thread(target=hotkey_thread, args=(self.q, self.stop, self.HOTKEYS), daemon=True)
        self.hk.start()
        self.root.after(30, self.poll)

        self.flash("Screen Draw ready - Ctrl+Alt+D to draw, Ctrl+Alt+Q to quit", 3500)

    # -- mode / HUD --
    def set_mode(self, on):
        self.drawing = on
        if on:
            self.catch.deiconify()
            self.catch.lift()
            self.catch.attributes("-topmost", True)
            self.catch.focus_force()
            self.show_hud()
        else:
            self.catch.withdraw()
            self.on_up(None)
            self.hide_hud()

    def show_hud(self):
        self.hide_hud()
        col = COLORS[self.color_i]
        cx = self.w // 2
        self.surface.create_rectangle(cx - 190, 10, cx + 190, 44, fill="#222222",
                                      outline=col, width=2, tags="hud")
        self.surface.create_oval(cx - 175, 19, cx - 159, 35, fill=col, outline=col, tags="hud")
        self.surface.create_text(cx + 10, 27, fill="#eeeeee", font=("Segoe UI", 10),
                                 text=f"DRAWING  pen {self.size}px   1-7 colour  +/- size  Esc exit",
                                 tags="hud")

    def hide_hud(self):
        self.surface.delete("hud")

    def flash(self, text, ms=2000):
        self.surface.delete("flash")
        cx = self.w // 2
        self.surface.create_rectangle(cx - 260, self.h - 70, cx + 260, self.h - 36,
                                      fill="#222222", outline="#555555", tags="flash")
        self.surface.create_text(cx, self.h - 53, text=text, fill="#eeeeee",
                                 font=("Segoe UI", 10), tags="flash")
        self.root.after(ms, lambda: self.surface.delete("flash"))

    # -- drawing --
    def on_down(self, e):
        self.stroke_n += 1
        self.cur = f"s{self.stroke_n}"
        self.last = (e.x, e.y)
        r = self.size / 2
        self.surface.create_oval(e.x - r, e.y - r, e.x + r, e.y + r,
                                 fill=COLORS[self.color_i], outline="", tags=self.cur)

    def on_move(self, e):
        if not self.cur:
            return
        self.surface.create_line(*self.last, e.x, e.y, fill=COLORS[self.color_i],
                                 width=self.size, capstyle="round", joinstyle="round",
                                 smooth=True, tags=self.cur)
        self.last = (e.x, e.y)

    def on_up(self, e):
        if self.cur:
            self.strokes.append(self.cur)
        self.cur = None

    def undo(self):
        if self.strokes:
            self.surface.delete(self.strokes.pop())

    def clear(self):
        for t in self.strokes:
            self.surface.delete(t)
        self.strokes.clear()

    def on_key(self, e):
        k = e.keysym.lower()
        if e.char and e.char in "1234567":
            self.color_i = int(e.char) - 1
        elif e.char in ("+", "="):
            self.size = min(60, self.size + 2)
        elif e.char in ("-", "_"):
            self.size = max(1, self.size - 2)
        elif k == "z":
            self.undo()
        elif k == "c":
            self.clear()
        else:
            return
        self.show_hud()

    # -- hotkeys --
    def poll(self):
        try:
            while True:
                cmd, arg = self.q.get_nowait()
                if cmd == "toggle":
                    self.set_mode(not self.drawing)
                elif cmd == "undo":
                    self.undo()
                elif cmd == "clear":
                    self.clear()
                elif cmd == "quit":
                    self.quit()
                    return
                elif cmd == "warn":
                    self.flash(arg, 4000)
                else:
                    self.on_command(cmd, arg)
        except queue.Empty:
            pass
        self.root.after(30, self.poll)

    def on_command(self, cmd, arg):
        """Hook for subclasses (e.g. ghost.py) to handle extra commands."""

    def quit(self):
        self.stop.set()
        user32.PostThreadMessageW(self.hk.native_id, 0x0012, 0, 0)  # WM_QUIT
        self.root.destroy()

    def run(self):
        self.root.mainloop()


if __name__ == "__main__":
    ScreenDraw().run()
