"""
Ghost - an invisible AI assistant that lives on your Windows desktop.

No app window, no interface: Ghost sits in the background, sees your screen when
you ask for something, and does it: draws on the screen, opens apps, clicks, types.

Press Ctrl+Alt+A, type (or press Win+H and SAY) something like:
    "open Notepad and write a shopping list"
    "circle the close button"
    "scroll down and tell me what this page is about"

Hotkeys:
  Ctrl+Alt+A   ask Ghost
  Ctrl+Alt+X   STOP whatever Ghost is doing
  Ctrl+Alt+D   draw yourself with the mouse (from screen_draw.py)
  Ctrl+Alt+Z   undo last drawing      Ctrl+Alt+C   clear all
  Ctrl+Alt+Q   quit

Needs: pip install -r requirements.txt, plus Claude API credentials
(`ant auth login`, or set ANTHROPIC_API_KEY).
"""

import math
import sys
import threading
import tkinter as tk

import control
from agent import Agent
from control import Desktop, Stopped
from screen_draw import (WS_EX_LAYERED, WS_EX_NOACTIVATE, WS_EX_TOOLWINDOW, WS_EX_TRANSPARENT,
                         ScreenDraw, add_exstyle, hwnd_of, user32)

BG, FG, DIM, ACCENT, WARN = "#222222", "#eeeeee", "#bbbbbb", "#32ade6", "#ffcc00"
WDA_EXCLUDEFROMCAPTURE = 0x11


def explain(error):
    """A short note for the user about why a request failed."""
    import anthropic
    if isinstance(error, (anthropic.AuthenticationError, anthropic.PermissionDeniedError)):
        return "Claude did not accept the sign-in. Check your API key or run `ant auth login`."
    if isinstance(error, anthropic.RateLimitError):
        return "Claude is rate limited right now. Try again in a minute."
    if isinstance(error, anthropic.APIStatusError):
        return f"Claude API error {error.status_code}: {error.message}"[:300]
    if isinstance(error, anthropic.APIConnectionError):
        return "Could not reach Claude. Check your internet connection."
    text = f"{type(error).__name__}: {error}"
    if any(word in text.lower() for word in ("authentication", "api_key", "credentials")):
        return "No Claude API sign-in: run `ant auth login` or set ANTHROPIC_API_KEY."
    return text[:300]


class Task:
    """One request. Runs on its own thread; everything visible goes through app.q."""

    def __init__(self, app, request, monitor):
        self.app, self.request = app, request
        self.stop = threading.Event()
        self.desktop = Desktop(self.stop, monitor)
        self.thread = threading.Thread(target=self.work, daemon=True)

    def post(self, fn, *args):
        # Ignored if the user has stopped this task in the meantime.
        self.app.q.put(("call", lambda: self.app.task is self and fn(*args)))

    def wait_for(self, event):
        while not event.wait(0.05):
            self.desktop.check()

    def work(self):
        try:
            note = Agent(self.app.make_client(), self.desktop, self).run(self.request)
        except Stopped:
            return
        except Exception as e:
            note = explain(e)
        self.post(self.app.finish, note)

    # -- what the agent can ask of the screen --
    def status(self, text):
        self.post(self.app.show_note, f"{text}...   (Ctrl+Alt+X to stop)", None)

    def approve(self, question):
        window, (x, y) = control.user32.GetForegroundWindow(), control.cursor_position()
        answered, answer = threading.Event(), []
        self.post(self.app.open_question, question, lambda yes: (answer.append(yes), answered.set()))
        self.wait_for(answered)
        # Put focus and mouse back where they were before the user clicked.
        control.user32.SetCursorPos(x, y)
        if control.user32.GetForegroundWindow() != window:
            control.user32.SetForegroundWindow(window)
        self.desktop.sleep(0.2)
        return answer[0]

    def draw(self, items, desktop):
        done = threading.Event()
        place = (desktop.left - self.app.x0, desktop.top - self.app.y0,
                 desktop.mw / desktop.w, desktop.mh / desktop.h)
        self.post(self.app.start_drawing, items, place, done)
        self.wait_for(done)


class Ghost(ScreenDraw):
    HOTKEYS = {**ScreenDraw.HOTKEYS, "A": "ask", "X": "stop"}

    def __init__(self):
        self.task = None
        self.can_stop = True
        self.jobs = []
        self.animating = False
        self.prompt_win = self.question_win = self.note_win = None
        self.note_timer = None
        self.monitor = control.active_monitor()
        self.user_window = None
        super().__init__()
        self.flash("Ghost is ready - press Ctrl+Alt+A and tell me what you need", 4000)

    def make_client(self):
        import anthropic
        return anthropic.Anthropic()

    # ---- commands ----
    def on_command(self, cmd, arg):
        if cmd == "ask":
            self.open_prompt()
        elif cmd == "stop":
            self.stop_task()
        elif cmd == "call":
            arg()
        elif cmd == "hotkey_taken" and arg == "stop":
            self.can_stop = False

    def set_mode(self, on):
        if on and self.task:
            return  # the pen layer would swallow Ghost's own clicks
        super().set_mode(on)

    def stop_task(self):
        if not self.task:
            return
        self.task.stop.set()
        self.task = None
        self.jobs.clear()
        self.close_question()
        self.flash("Stopped", 2000)

    def finish(self, note):
        self.task = None
        self.flash(note, max(5000, len(note) * 70))

    def quit(self):
        if self.task:
            self.task.stop.set()
            if self.task.thread.is_alive():
                self.task.thread.join(1)  # let it release keys and buttons
        super().quit()

    # ---- small windows ----
    def popup(self, width, border):
        win = tk.Toplevel(self.root)
        win.withdraw()
        win.overrideredirect(True)
        win.attributes("-topmost", True)
        win.configure(bg=BG, highlightbackground=border, highlightcolor=border, highlightthickness=2)
        win.minsize(width, 1)
        return win

    def place(self, win, width, above_bottom, exstyle):
        """Show a popup at the bottom centre of the monitor in use, hidden from screenshots."""
        found = control.monitors()
        _, left, top, w, h = found[min(self.monitor, len(found) - 1)]
        win.update_idletasks()
        height = win.winfo_reqheight()
        win.geometry(f"{width}x{height}+{left + (w - width) // 2}+{top + h - height - above_bottom}")
        win.deiconify()
        add_exstyle(win, exstyle)
        user32.SetWindowDisplayAffinity(hwnd_of(win), WDA_EXCLUDEFROMCAPTURE)

    def show_note(self, text, ms):
        if self.note_timer:
            self.root.after_cancel(self.note_timer)
            self.note_timer = None
        if not self.note_win:
            self.note_win = self.popup(560, ACCENT)
            self.note_win.attributes("-alpha", 0.95)
            self.note_label = tk.Label(self.note_win, bg=BG, fg=FG, font=("Segoe UI", 10),
                                       wraplength=520, justify="center")
            self.note_label.pack(padx=16, pady=9)
        self.note_label.configure(text=text)
        self.place(self.note_win, 560, 60,
                   WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE)
        if ms:
            self.note_timer = self.root.after(ms, self.hide_note)

    def hide_note(self):
        self.note_timer = None
        self.note_win.withdraw()

    def flash(self, text, ms=2000):
        self.show_note(text, ms)

    def open_question(self, question, answer):
        self.close_question()
        win = self.question_win = self.popup(560, WARN)
        tk.Label(win, text="Ghost needs your OK", bg=BG, fg=WARN,
                 font=("Segoe UI", 9, "bold")).pack(anchor="w", padx=16, pady=(12, 2))
        tk.Label(win, text=question, bg=BG, fg=FG, font=("Segoe UI", 12), wraplength=520,
                 justify="left").pack(anchor="w", padx=16)
        row = tk.Frame(win, bg=BG)
        row.pack(anchor="e", padx=16, pady=12)
        for text, yes, color in (("No", False, "#444444"), ("Yes, do it", True, "#0a60ff")):
            tk.Button(row, text=text, bg=color, fg="white", relief="flat", padx=16, pady=4,
                      font=("Segoe UI", 10), takefocus=False,
                      command=lambda y=yes: (self.close_question(), answer(y))
                      ).pack(side="left", padx=(8, 0))
        # Mouse only and never focused, so a stray Enter cannot approve anything.
        self.place(win, 560, 120, WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE)

    def close_question(self):
        if self.question_win:
            self.question_win.destroy()
            self.question_win = None

    # ---- prompt box ----
    def open_prompt(self):
        if self.task:
            self.flash("Still working on the last one. Ctrl+Alt+X stops it.", 3000)
            return
        if not self.can_stop:
            self.flash("Another app is using Ctrl+Alt+X, my stop key, so I won't take control. "
                       "Close that app and restart me.", 8000)
            return
        if self.prompt_win:
            self.close_prompt()
        else:
            self.user_window = control.user32.GetForegroundWindow()
            self.monitor = control.active_monitor()
        self.set_mode(False)
        win = self.prompt_win = self.popup(640, ACCENT)
        tk.Label(win, text="What can I do?   (Win+H to speak  ·  Enter to send  ·  Esc to cancel)",
                 bg=BG, fg=DIM, font=("Segoe UI", 9)).pack(anchor="w", padx=12, pady=(10, 4))
        entry = tk.Entry(win, font=("Segoe UI", 14), bg="#111111", fg="white",
                         insertbackground="white", relief="flat")
        entry.pack(fill="x", padx=12, pady=(0, 12), ipady=6)
        entry.bind("<Return>", lambda e: self.submit(entry.get()))
        entry.bind("<Escape>", lambda e: self.close_prompt())
        self.place(win, 640, 120, WS_EX_TOOLWINDOW)
        win.after(50, lambda: win.winfo_exists() and (win.focus_force(), entry.focus_set()))

    def close_prompt(self):
        if self.prompt_win:
            self.prompt_win.destroy()
            self.prompt_win = None
            if self.user_window:  # back to the app the user was in
                control.user32.SetForegroundWindow(self.user_window)

    def submit(self, text):
        text = text.strip()
        self.close_prompt()
        if not text:
            return
        self.task = Task(self, text, self.monitor)
        self.show_note("Thinking...   (Ctrl+Alt+X to stop)", None)
        # Let the app underneath come back to the front first.
        self.root.after(200, self.task.thread.start)

    # ---- animated drawing ----
    def start_drawing(self, items, place=(0, 0, 1, 1), done=None):
        ox, oy, sx, sy = place
        self.ink.lift()  # other always-on-top windows may have covered the drawing layer
        self.stroke_n += 1
        tag = f"ai{self.stroke_n}"
        for it in items:
            pts = it["points"]
            xy = [(ox + pts[i] * sx, oy + pts[i + 1] * sy) for i in range(0, len(pts) - 1, 2)]
            if not xy:
                continue
            width = max(1.0, float(it["width"]))
            if it["kind"] == "text":
                self.jobs.append(("text", tag, xy[0], self.safe_color(it["color"]), width * sy, it["text"]))
                continue
            if len(xy) == 1:
                xy.append(xy[0])
            for a, b in zip(xy, xy[1:]):
                self.jobs.append(("line", tag, a, b, self.safe_color(it["color"]), width))
        if done:
            self.jobs.append(("done", done))
        self.strokes.append(tag)  # one undo removes the whole AI drawing
        if not self.animating:
            self.animating = True
            self.animate()

    def safe_color(self, color):
        try:
            self.root.winfo_rgb(color)
            return color
        except tk.TclError:
            return "#ff3b30"

    def animate(self):
        for _ in range(6):  # segments per frame -> drawing speed
            if not self.jobs:
                self.animating = False
                return
            kind, *job = self.jobs.pop(0)
            if kind == "line":
                tag, a, b, color, width = job
                self.surface.create_line(*a, *b, fill=color, width=width,
                                         capstyle="round", joinstyle="round", tags=tag)
            elif kind == "text":
                tag, p, color, size, text = job
                self.surface.create_text(*p, text=text, fill=color, tags=tag,
                                         font=("Segoe UI", -max(10, int(size)), "bold"))
            else:
                job[0].set()
        self.root.after(12, self.animate)


DEMO = [
    {"kind": "line", "color": "#ffcc00", "width": 6, "text": "",
     "points": sum(([500 + 150 * math.cos(t / 20 * math.tau), 400 + 150 * math.sin(t / 20 * math.tau)]
                    for t in range(21)), [])},
    {"kind": "line", "color": "#ffffff", "width": 8, "points": [450, 360, 452, 362], "text": ""},
    {"kind": "line", "color": "#ffffff", "width": 8, "points": [550, 360, 552, 362], "text": ""},
    {"kind": "line", "color": "#ff3b30", "width": 5, "text": "",
     "points": sum(([500 + 80 * math.cos(t / 10 * math.pi), 420 + 60 * math.sin(t / 10 * math.pi)]
                    for t in range(11)), [])},
    {"kind": "text", "color": "#32ade6", "width": 37, "points": [500, 600], "text": "hello!"},
]

if __name__ == "__main__":
    app = Ghost()
    if "--demo" in sys.argv:  # draws a sample without calling the API
        app.root.after(500, lambda: app.start_drawing(DEMO))
    app.run()
