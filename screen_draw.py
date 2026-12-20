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

On a Mac, Alt is the Option key.
"""

import queue
import tkinter as tk

import system

COLORS = ["#ff3b30", "#ffcc00", "#34c759", "#32ade6", "#0a60ff", "#ff2dff", "#ffffff"]

# ---- App -----------------------------------------------------------------
class ScreenDraw:
    HOTKEYS = {system.PEN_KEY: "toggle", "Z": "undo", "C": "clear", "Q": "quit"}

    def __init__(self):
        self.x0, self.y0, self.w, self.h = system.virtual_screen()
        in_use = system.foreground()

        self.root = tk.Tk()
        self.root.withdraw()
        system.prepare(self.root)

        # Layer 1: shows the ink. Transparent + click-through.
        self.ink, self.surface = system.make_ink(self.root, self.x0, self.y0, self.w, self.h)

        self.glass = system.make_glass(self.on_down, self.on_move, self.on_up, lambda: self.set_mode(False))

        # Layer 2: almost invisible mouse catcher, only shown in drawing mode.
        self.catch = tk.Toplevel(self.root)
        system.float_window(self.catch, focusable=True)
        self.catch.geometry(f"{self.w}x{self.h}+{self.x0}+{self.y0}")
        self.catch.configure(bg="black", cursor="pencil")
        self.catch.attributes("-topmost", True)
        if not self.glass:
            self.catch.attributes("-alpha", system.CATCH_ALPHA)
        if in_use:  # creating the layers took the keyboard; give it back
            system.focus(in_use)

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

        self.before_pen = None  # the window to give the keyboard back to

        self.q = queue.Queue()
        self.hotkeys = system.Hotkeys(self.q, self.HOTKEYS)
        self.root.after(30, self.poll)

        self.flash(f"Screen Draw ready - {system.CHORD}+{system.PEN_KEY} to draw, {system.CHORD}+Q to quit", 3500)

    # -- mode / HUD --
    def set_mode(self, on):
        was, self.drawing = self.drawing, on
        if on:
            if not was:
                self.before_pen = system.foreground()
            if not system.SPANS_MONITORS:  # cover the monitor the mouse is on
                x, y = system.cursor()
                found = system.monitors()
                _, left, top, w, h = next((m for m in found if m[1] <= x < m[1] + m[3]
                                           and m[2] <= y < m[2] + m[4]), found[0])
                self.catch.geometry(f"{w}x{h}+{left}+{top}")
            if self.glass:  # it catches the mouse, so the Tk window is only there for the keyboard
                self.catch.geometry(f"1x1+{self.x0}+{self.y0}")
                self.glass.show(self.x0, self.y0, self.w, self.h)
                self.watch_glass()
            self.catch.deiconify()
            system.style_window(self.catch, focusable=True)
            self.catch.lift()
            self.catch.attributes("-topmost", True)
            self.catch.focus_force()
            self.root.after(100, lambda: self.drawing and system.give_keyboard(self.catch))
            self.show_hud()
        else:
            self.catch.withdraw()
            if self.glass:
                self.glass.hide()
            if was:
                system.focus(self.before_pen)
            self.on_up(None)
            self.hide_hud()

    def watch_glass(self):
        if self.drawing:
            self.glass.pump()
            self.root.after(8, self.watch_glass)

    def show_hud(self):
        self.hide_hud()
        col = COLORS[self.color_i]
        cx = self.w // 2
        self.surface.create_rectangle(cx - 215, 10, cx + 215, 44, fill="#222222",
                                      outline=col, width=2, tags="hud")
        self.surface.create_oval(cx - 202, 19, cx - 186, 35, fill=col, outline=col, tags="hud")
        self.surface.create_text(cx + 10, 27, fill="#eeeeee", font=system.font(10),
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
                                 font=system.font(10), tags="flash")
        self.root.after(ms, lambda: self.surface.delete("flash"))

    # -- drawing --
    def at(self, e):
        return e.x_root - self.x0, e.y_root - self.y0

    def on_down(self, e):
        self.stroke_n += 1
        self.cur = f"s{self.stroke_n}"
        x, y = self.last = self.at(e)
        r = self.size / 2
        self.surface.create_oval(x - r, y - r, x + r, y + r,
                                 fill=COLORS[self.color_i], outline="", tags=self.cur)

    def on_move(self, e):
        if not self.cur:
            return
        x, y = self.at(e)
        self.surface.create_line(*self.last, x, y, fill=COLORS[self.color_i],
                                 width=self.size, capstyle="round", joinstyle="round",
                                 smooth=True, tags=self.cur)
        self.last = (x, y)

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
        self.hotkeys.stop()
        self.root.destroy()

    def run(self):
        self.root.mainloop()


if __name__ == "__main__":
    ScreenDraw().run()
