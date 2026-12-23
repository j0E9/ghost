"""
Ghost - an invisible AI assistant that lives on your desktop (Windows, macOS, Linux).

No app window: just a small logo docked at the bottom of the screen. Ask for something
and Ghost looks at your screen and does it: draws, opens apps, clicks, types.

Say "Hey Ghost" and what you want, or press Ctrl+Alt+A or click the logo and type it:
    "open Notepad and write a shopping list"
    "circle the close button"
    "what is on my screen?"
Simple ones such as "open Notepad", "scroll down" or "volume up" run without Claude (commands.py).

Hotkeys (on a Mac, Alt is the Option key):
  Ctrl+Alt+A   ask Ghost
  Ctrl+Alt+X   STOP whatever Ghost is doing
  Ctrl+Alt+M   microphone on / off
  Ctrl+Alt+D   draw yourself with the mouse (from screen_draw.py)
  Ctrl+Alt+Z   undo last drawing      Ctrl+Alt+C   clear all
  Ctrl+Alt+Q   quit

Needs: pip install -r requirements.txt. Anything beyond the built-in commands also needs
Claude API credentials (`ant auth login`, or set ANTHROPIC_API_KEY).
"""

import math
import sys
import threading
import time
import tkinter as tk
import tkinter.font
import unicodedata

import commands
import control
import system
from agent import Agent
from control import Desktop, Stopped
from dock import ASKING, BODY, DIM, TEXT, Dock, button
from screen_draw import ScreenDraw
from voice import Listener, interpret


NO_SIGN_IN = "No Claude API sign-in: run `ant auth login` or set ANTHROPIC_API_KEY."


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
        return NO_SIGN_IN
    return text[:300]


def spell_out(text, width=76, most=14):
    """Lines for the approval card that show every character of `text`, or ValueError if it is too long.

    Invisible characters and ones that reorder text are written as codes, so nothing can hide."""
    lines = []
    for line in text.replace("\t", "    ").split("\n"):
        row, used = "", 0
        for c in line:
            if unicodedata.category(c)[0] == "C" or unicodedata.category(c) in ("Zl", "Zp"):
                c = f"<{ord(c):04X}>"
            wide = sum(2 if unicodedata.east_asian_width(x) in "WF" else 1 for x in c)
            if used + wide > width:
                lines.append(row)
                row, used = "", 0
            row, used = row + c, used + wide
        lines.append(row)
    if len(lines) > most:
        raise ValueError(f"That is too long to show the user in full ({len(lines)} lines, {most} fit). "
                         "Do it in smaller steps")
    return "\n".join(lines)


class Task:
    """One request. Runs on its own thread; everything visible goes through app.q."""

    def __init__(self, app, request, monitor, command=None):
        self.app, self.request, self.command = app, request, command
        self.stop = threading.Event()
        self.desktop = Desktop(self.stop, monitor)
        self.window = app.user_window
        self.earlier = app.earlier()
        self.thread = threading.Thread(target=self.work, daemon=True)

    def post(self, fn, *args):
        # Ignored if the user has stopped this task in the meantime.
        self.app.q.put(("call", lambda: self.app.task is self and fn(*args)))

    def wait_until(self, event):
        while not event.wait(0.05):
            self.desktop.check()

    def wait_for(self, window):
        """Ghost has just had the keyboard or a click. Let the user's app get it back first."""
        end, steady = time.monotonic() + 1.5, 0
        while window and steady < 3 and time.monotonic() < end:
            steady = steady + 1 if system.foreground() == window else 0
            self.desktop.sleep(0.03)

    def work(self):
        reason = "I need Claude for that"
        try:
            self.wait_for(self.window)
            if self.command:
                try:
                    return self.post(self.app.finish, commands.run(self.command, self.desktop, self), 2000)
                except commands.NotMine as e:
                    reason = str(e)
                    self.status("Thinking")
                except Stopped:
                    raise
                except Exception as e:
                    return self.post(self.app.finish, str(e)[:300])
            note = Agent(self.app.make_client(), self.desktop, self).run(self.request, self.earlier)
        except Stopped:
            return
        except Exception as e:
            note = explain(e)
            if note == NO_SIGN_IN:
                note = f'{reason}. {NO_SIGN_IN} Say "help" for what I can do without it.'
        self.post(self.app.finish, note)

    # -- what the agent can ask of the screen --
    def status(self, text):
        self.post(self.app.show_status, text)

    def approve(self, question, detail=""):
        if len(question) > (200 if detail else 300):  # it must fit on the card in full
            raise ValueError("Ask in one short sentence")
        question, detail = " ".join(question.split()), spell_out(detail)
        window, (x, y) = system.foreground(), system.cursor()
        answered, answer = threading.Event(), []
        self.post(self.app.open_question, question, lambda yes: (answer.append(yes), answered.set()), detail)
        self.wait_until(answered)
        # Put focus and mouse back where they were before the user clicked.
        system.set_cursor(x, y)
        if window:  # always: the system may still be about to move the focus elsewhere
            system.focus(window)
        self.desktop.sleep(0.2)
        self.wait_for(window)
        return answer[0]

    def copy(self, text):
        self.post(self.app.copy, text)

    def clear(self):
        self.post(self.app.clear)

    def draw(self, items, desktop):
        done = threading.Event()
        place = (desktop.left - self.app.x0, desktop.top - self.app.y0,
                 desktop.mw / desktop.w, desktop.mh / desktop.h)
        self.post(self.app.start_drawing, items, place, done)
        self.wait_until(done)


class Ghost(ScreenDraw):
    HOTKEYS = {**ScreenDraw.HOTKEYS, "A": "ask", "X": "stop", "M": "mic"}

    def __init__(self):
        self.task = None
        self.can_stop = True
        self.jobs = []
        self.animating = False
        self.dock = None
        self.monitor = control.active_monitor()
        self.user_window = None
        self.awake_until = 0
        self.past = []  # (when, request, closing note), so that "now do it again" makes sense
        self.refuse = None  # answers "no" to the open question
        super().__init__()
        self.dock = Dock(self.root, self.open_prompt, self.monitor)
        self.flash("Waking up...", 4000)
        self.stay_on_top()
        self.ears = self.dock.mic = Listener(
            lambda text: self.q.put(("heard", text)), lambda *state: self.q.put(("ears", state)))
        self.ears.start()

    def stay_on_top(self):
        if system.tend():
            self.ink.lift()
            self.dock.lift()
        self.root.after(500, self.stay_on_top)

    def make_client(self):
        import anthropic
        return anthropic.Anthropic()

    # ---- commands ----
    def on_command(self, cmd, arg):
        if cmd == "ask":
            self.open_prompt()
        elif cmd == "stop":
            self.stop_task()
        elif cmd == "heard":
            self.on_heard(arg)
        elif cmd == "ears":
            self.on_ears(*arg)
        elif cmd == "mic":
            self.toggle_mic()
        elif cmd == "call":
            arg()
        elif cmd == "hotkey_taken" and arg == "stop":
            self.can_stop = False

    def set_mode(self, on):
        if on and self.task:
            return  # the pen layer would swallow Ghost's own clicks
        super().set_mode(on)

    def copy(self, text):
        self.root.clipboard_clear()
        self.root.clipboard_append(text)

    # ---- voice ----
    def on_ears(self, state, message):
        if self.task or self.dock.kind in ("prompt", "listening"):
            return
        if state == "on":
            self.flash('I\'m listening. Say "Hey Ghost" and what you need', 4000)
        else:
            self.flash(f"{message}. {system.CHORD}+A still works.", 8000)

    def toggle_mic(self):
        if self.ears.running:
            self.ears.close()
            if self.dock.kind == "listening":
                self.dock.rest()
            if not self.task and self.dock.kind != "prompt":
                self.flash(f"Microphone off. {system.CHORD}+M turns it back on", 3000)
        else:
            self.ears.start()

    def on_heard(self, text):
        if not self.ears.running:
            return
        state = ("asking" if self.dock.kind == "question" else "busy" if self.task
                 else "awake" if self.dock.kind == "listening" else "idle")
        kind, request = interpret(text, state) or (None, "")
        if kind == "stop":
            self.stop_task()
            if state == "awake":
                self.dock.rest()
        elif kind == "no":
            self.refuse()
        elif kind == "wake":
            self.listen_now()
        elif kind == "ask" and self.get_ready():
            self.submit(request, spoken=True)

    def listen_now(self):
        """Heard just "Hey Ghost": whatever is said next is the request."""
        if not self.get_ready():
            return
        self.dock.show("listening", lambda f: self.label(f, "I'm listening...", 12).pack(
            padx=(0, self.dock.px(120))))
        self.awake_until = time.monotonic() + 8
        self.fall_asleep()

    def fall_asleep(self):
        if self.dock.kind != "listening":
            return
        if time.monotonic() > self.awake_until and not self.ears.hearing:
            self.dock.rest()
        else:
            self.root.after(200, self.fall_asleep)

    def stop_task(self):
        if not self.task:
            if self.dock.kind == "note":  # done reading a long answer
                self.dock.rest()
            return
        self.task.stop.set()
        self.task = None
        self.jobs.clear()
        self.flash("Stopped", 2000)

    def earlier(self, minutes=15, most=5):
        """What was asked just before, for follow-up requests. Kept in memory only."""
        now = time.monotonic()
        self.past = [p for p in self.past if now - p[0] < minutes * 60][-most:]
        return [p[1:] for p in self.past]

    def finish(self, note, least=5000):
        if self.task:
            self.past.append((time.monotonic(), self.task.request[:500], note[:500]))
        self.task = None
        self.flash(note, max(least, len(note) * 70))

    def quit(self):
        self.ears.close()
        if self.task:
            self.task.stop.set()
            if self.task.thread.is_alive():
                self.task.thread.join(1)  # let it release keys and buttons
        super().quit()

    # ---- what the dock turns into ----
    def label(self, parent, text, size=11, color=TEXT, bold=False):
        return tk.Label(parent, text=text, bg=BODY, fg=color, font=system.font(size, bold), bd=0,
                        wraplength=self.dock.px(460), justify="left")

    def flash(self, text, ms=2000):
        if self.dock:  # the base class says hello before the dock exists
            self.dock.show("note", lambda f: self.label(f, text).pack(), ms=ms)

    def show_status(self, text):
        if self.dock.kind == "status":
            self.status_text.configure(text=text)
            return

        def build(f):
            row = tk.Frame(f, bg=BODY, width=self.dock.px(330), height=self.dock.px(24))
            row.pack_propagate(False)  # fixed size, so the dock holds still between steps
            row.pack()
            self.label(row, system.CHORD + "+X to stop", 9, DIM).pack(side="right")
            self.status_text = tk.Label(row, text=text, bg=BODY, fg=TEXT, font=system.font(11), anchor="w")
            self.status_text.pack(side="left", fill="x", expand=True)
        self.dock.show("status", build)

    def open_question(self, question, answer, detail=""):
        shown = time.monotonic()

        def choose(yes):
            if yes and time.monotonic() - shown < 0.8:
                return  # a click already on its way when the card popped up
            self.show_status("Going on" if yes else "Okay, not doing that")
            answer(yes)

        self.refuse = lambda: choose(False)

        def build(f):
            self.label(f, "Is this okay?", 9, "#ffc861", bold=True).pack(anchor="w")
            self.label(f, question, 12).pack(anchor="w", pady=(2, 12))
            if detail:  # exactly what will happen, letter for letter
                family = tkinter.font.nametofont("TkFixedFont").actual("family")
                tk.Label(f, text=detail, bg="#20222d", fg=TEXT, font=(family, system.font(9)[1]), justify="left",
                         anchor="w", padx=self.dock.px(10), pady=self.dock.px(6)).pack(fill="x", pady=(0, 12))
            row = tk.Frame(f, bg=BODY)
            row.pack(anchor="e")
            px = self.dock.s
            self.no = button(row, "No", None, lambda: choose(False), px)
            self.yes = button(row, "Yes, do it", ASKING, lambda: choose(True), px)
            self.no.pack(side="left", padx=(0, 8))
            self.yes.pack(side="left")
        # Mouse only and never focused, so a stray Enter cannot approve anything.
        self.dock.show("question", build, asking=True, clickable=True)

    def get_ready(self):
        """Can Ghost take a request now? Also moves the dock to where the user is."""
        if self.task:
            return False  # the dock is already showing what Ghost is doing
        if not self.can_stop:
            self.flash(system.cannot_control() or f"Another app is using {system.CHORD}+X, my stop key, so I "
                       "won't take control. Close that app and restart me.", 8000)
            return False
        self.set_mode(False)
        if self.dock.kind != "prompt":
            self.user_window = system.foreground()
            self.monitor = control.active_monitor()
            self.dock.set_monitor(self.monitor)
        return True

    def open_prompt(self):
        if self.dock.kind == "prompt":
            self.close_prompt()
            return
        if not self.get_ready():
            return

        def build(f):
            px = self.dock.px
            row = tk.Frame(f, bg=BODY, width=px(520), height=px(34))
            row.pack_propagate(False)
            row.pack()
            self.label(row, system.DICTATION or "Enter to send", 9, DIM).pack(side="right", padx=(10, 0))
            entry = self.entry = tk.Entry(row, font=system.font(14), bg=BODY, fg=TEXT, bd=0,
                                          insertbackground="#6ef0ff", insertwidth=2, relief="flat",
                                          highlightthickness=0, selectbackground="#7c5cff")
            entry.pack(side="left", fill="both", expand=True)
            hint = tk.Label(entry, text="What can I do for you?", bg=BODY, fg=DIM,
                            font=system.font(14), bd=0, cursor="xterm")
            hint.place(x=3, rely=.5, anchor="w")
            hint.bind("<Button-1>", lambda e: entry.focus_set())
            typed = entry.typed = tk.StringVar(entry)
            typed.trace_add("write", lambda *_: hint.place_forget() if typed.get()
                            else hint.place(x=3, rely=.5, anchor="w"))
            entry.configure(textvariable=typed)
            entry.bind("<Return>", lambda e: self.submit(entry.get()))
            entry.bind("<Escape>", lambda e: self.close_prompt())
        self.dock.show("prompt", build, clickable=True, focus=True)
        # Take the keyboard right away, so nothing typed during the animation is lost.
        self.take_keyboard(self.entry)

    def take_keyboard(self, entry, tries=8):
        """Some systems refuse the keyboard until the window is really on screen, so ask again."""
        if self.dock.kind != "prompt" or entry is not self.entry:
            return
        self.dock.content.focus_force()
        ready = system.give_keyboard(self.dock.content)
        entry.focus_set()
        if tries and not (ready and self.root.focus_get() is entry):
            self.root.after(60, lambda: self.take_keyboard(entry, tries - 1))

    def close_prompt(self):
        if self.dock.kind == "prompt":
            self.dock.rest()
            if self.user_window:  # back to the app the user was in
                system.focus(self.user_window)

    def submit(self, text, spoken=False):
        text = text.strip()
        self.close_prompt()
        if not text:
            return
        command = commands.parse(text, spoken)
        problem = system.cannot_control()
        if problem and not (command and command.name in commands.HARMLESS):
            self.flash(problem + '. Say "help" for what I can do.', 10000)
            return
        self.task = Task(self, text, self.monitor, command)
        if spoken:
            # Show what was heard for a moment, in time to stop a misheard request.
            def build(f):
                self.label(f, f"\u201c{text}\u201d", 12).pack(anchor="w")
                self.label(f, f'Say "stop" or press {system.CHORD}+X to cancel', 9, DIM).pack(anchor="w")
            self.dock.show("heard", build)
        else:
            self.show_status("On it" if command else "Thinking")
        task = self.task
        # Typed: just let the app underneath come back to the front first.
        wait = 200 if not spoken else 600 if command and command.quick else 1800
        self.root.after(wait, lambda: self.task is task and task.thread.start())

    # ---- animated drawing ----
    def start_drawing(self, items, place=(0, 0, 1, 1), done=None):
        ox, oy, sx, sy = place
        self.ink.lift()  # other always-on-top windows may have covered the drawing layer
        self.dock.lift()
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
                                         font=(system.font(10)[0], -max(10, int(size)), "bold"))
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
