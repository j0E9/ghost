"""
Ghost - an invisible AI assistant that lives on your desktop (Windows, macOS, Linux).

No app window: just a small logo docked at the bottom of the screen. Ask for something
and Ghost looks at your screen and does it: draws, opens apps, clicks, types.

Say "Hey Ghost" and what you want, or press Ctrl+Alt+A or click the logo and type it:
    "open Notepad and write a shopping list"
    "circle the close button"
    "what is on my screen?"
Simple ones such as "open Notepad", "scroll down" or "volume up" run without Claude (commands.py).

Right-click the logo for the settings (panel.py), such as your Claude API key.

Hotkeys (on a Mac, Alt is the Option key):
  Ctrl+Alt+A   ask Ghost
  Ctrl+Alt+X   STOP whatever Ghost is doing
  Ctrl+Alt+M   microphone on / off
  Ctrl+Alt+D   draw yourself with the mouse (from screen_draw.py)
  Ctrl+Alt+Z   undo last drawing      Ctrl+Alt+C   clear all
  Ctrl+Alt+Q   quit

Needs: pip install -r requirements.txt. Anything beyond the built-in commands also needs
a Claude API key, which goes into the settings.
"""

import math
import sys
import threading
import io
import os
import re
import time
import tkinter as tk
import tkinter.font
import unicodedata

from PIL import ImageTk

import commands
import control
import devices
import settings
import pictures
import timers
from watcher import Watcher
import system
from agent import Agent, study
from control import Desktop, Stopped
from dock import ASKING, BODY, DIM, TEXT, Dock, button
from panel import Panel
from screen_draw import ScreenDraw
from speech import Speaker
import voice
from voice import Listener, download, interpret


NO_SIGN_IN = "I have no Claude API key yet: right-click my logo to add one."


def explain(error):
    """A short note for the user about why a request failed."""
    import anthropic
    if isinstance(error, (anthropic.AuthenticationError, anthropic.PermissionDeniedError)):
        return "Claude did not accept the sign-in. Right-click my logo to check your API key."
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


# Requests that may be about the last minute and a half of a film or video, not only the screen now.
WATCHING = re.compile(
    r"\bwhat (?:just )?happen|\bwhat(?:'s| is| was) (?:going on|happening)|\b(?:this|that|the last) scene"
    r"|\bexplain (?:this|that|the scene|what)|\brecap\b|\bdid i miss|\bi missed|\bwhat did (?:he|she|they|it) (?:say|do|mean)"
    r"|\bwhy did (?:he|she|they|it|that)|\bwho (?:is|was|are|were) (?:that|this|he|she|they|the (?:man|woman|guy|girl|boy|kid|person|people))\b|\bthe (?:plot|story) so far", re.I)


class Task:
    """One request. Runs on its own thread; everything visible goes through app.q."""

    def __init__(self, app, request, monitor, command=None, spoken=False):
        self.app, self.request, self.command, self.spoken = app, request, command, spoken
        self.read_out = False
        self.card = False  # a card of pictures or links is up, so the closing note must not replace it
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
            agent = Agent(self.app.make_client(), self.desktop, self)
            agent.devices = self.devices
            agent.design = self.app.design if self.earlier else None  # so that "make it taller" works
            if WATCHING.search(self.request):  # "what just happened?" while watching a film together
                agent.frames = self.app.watcher.recent()
            try:
                note = agent.run(self.request, self.earlier)
            finally:
                self.app.design = agent.design
        except Stopped:
            return
        except Exception as e:
            note = explain(e)
            if note == NO_SIGN_IN:
                note = f'{reason}. {NO_SIGN_IN} Say "help" for what I can do without it.'
        self.post(self.app.finish, note)

    # -- what the agent can ask of the screen --
    def status(self, text):
        if self.card:  # pictures or links are up: they stay until the user closes them
            return
        self.post(self.app.show_status, text)

    def approve(self, question, detail=""):
        if len(question) > (200 if detail else 300):  # it must fit on the card in full
            raise ValueError("Ask in one short sentence")
        question, detail = " ".join(question.split()), spell_out(detail)
        return self._ask(question, detail)

    def confirm(self, question, frames):
        """Show pictures of a design. Returns True, False, or what the user said to change."""
        return self._ask(question, frames=frames)

    def picture_size(self):
        return self.app.dock.px(440), self.app.dock.px(215)

    @property
    def devices(self):
        """The devices.Watch, or None while the user has it turned off."""
        return self.app.devices if self.app.devices.on else None

    def talk(self, on):
        self.app.talk = on

    def show_pictures(self, thing):
        """Find a few free pictures of `thing` and show them, with Save and Close."""
        found = pictures.search(thing, self.desktop.check)
        if not found:
            return f"I couldn't find pictures of {thing}"
        self.card = True
        self.post(self.app.show_pictures, thing, found)
        return f"Here's what {thing} looks like"

    def show_links(self, title, items):
        """Show web results to choose from. `items`: [{"title", "url", "note"}], http(s) only."""
        items = [i for i in items if str(i.get("url", "")).startswith(("https://", "http://"))][:8]
        if not items:
            raise ValueError("No web addresses to show")
        self.card = True
        self.post(self.app.show_links, str(title)[:120] or "Is it one of these?", items)
        return f"Showed {len(items)} result{'s' * (len(items) != 1)}"

    def watch(self, on):
        if on:
            self.app.watch_monitor = control.active_monitor()
            return self.app.watcher.start()
        return self.app.watcher.end()

    def read_aloud(self, text):
        """Read it out loud now, asked for or not. "Stop" ends it."""
        self.read_out = True  # so that the closing note does not cut it short
        self.app.speaker.say(text, most=6000)

    def point(self, x, y, label, wait, seconds=8):
        """Point at a place on the screen. With `wait`, until the user clicks there; returns whether they did."""
        done, clicked = threading.Event(), []
        self.post(self.app.start_pointing, x, y, label, 90 if wait else seconds,
                  (lambda yes: (clicked.append(yes), done.set())) if wait else None)
        if wait:
            self.post(self.app.say, self, label)
            self.wait_until(done)
        return bool(clicked and clicked[0])

    def _ask(self, question, detail="", frames=None):
        window, (x, y) = system.foreground(), system.cursor()
        answered, answer = threading.Event(), []
        self.post(self.app.open_question, question, lambda yes: (answer.append(yes), answered.set()), detail, frames)
        self.post(self.app.say, self, question)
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
        self.awake_until = self.woken = self.shown_until = 0
        settings.load()
        self.speaker = Speaker(lambda: (settings.get("voice"), settings.get("speed")))
        self.talk = None  # out loud: True always, False never, None when asked out loud
        self.turns = 0  # requests in a row without the wake phrase
        self.design = None  # the latest 3D design
        self.pointing = None
        self.confirming = False
        self.downloading = False  # the speech model
        self.entry = self.panel = None  # the type box and the settings, once they have been open
        self.past = []  # (when, request, closing note), so that "now do it again" makes sense
        self.refuse = None  # answers "no" to the open question
        super().__init__()
        self.dock = Dock(self.root, self.open_prompt, self.monitor, self.open_settings)
        self.flash("Waking up...", 4000)
        self.stay_on_top()
        self.ears = self.dock.mic = Listener(
            lambda text, echo: self.q.put(("heard", (text, echo))), lambda *state: self.q.put(("ears", state)),
            lambda: self.speaker.speaking)
        self.devices = devices.Watch(self.new_device)
        self.use_settings()
        self.watch_monitor = self.monitor
        self.watcher = Watcher(self.watch_area, control.grab)
        timers.on_ring = lambda note: self.q.put(("call", lambda: self.ring(note)))
        self.root.after(7000, self.welcome)

    def welcome(self):
        """Somebody without an API key should find out where it goes."""
        def look():
            if not settings.sign_in():
                self.q.put(("call", lambda: not self.task and self.dock.kind in ("rest", "note") and self.flash(
                    "Right-click my logo to add your Claude API key", 6000)))
        threading.Thread(target=look, daemon=True).start()

    def stay_on_top(self):
        if system.tend():
            self.ink.lift()
            self.dock.lift()
        self.root.after(500, self.stay_on_top)

    def make_client(self):
        return settings.client()

    # ---- commands ----
    def on_command(self, cmd, arg):
        if cmd == "ask":
            self.open_prompt()
        elif cmd == "stop":
            self.stop_task()
        elif cmd == "heard":
            self.on_heard(*arg)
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
        if self.task or self.dock.kind in ("prompt", "listening", "settings"):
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
            if not self.task and self.dock.kind not in ("prompt", "settings"):
                self.flash(f"Microphone off. {system.CHORD}+M turns it back on", 3000)
        else:
            self.ears.start()

    def on_heard(self, text, echo=False):
        if not self.ears.running:
            return
        state = ("speaking" if echo else "confirming" if self.dock.kind == "question" and self.confirming
                 else "asking" if self.dock.kind == "question" else "busy" if self.task
                 else "awake" if self.awake() else "idle")
        kind, request = interpret(text, state) or (None, "")
        if kind == "stop":
            self.stop_task()
            if state == "awake":
                self.dock.rest()
        elif kind == "sleep":
            self.fall_asleep(now=True)
        elif kind == "no":
            self.refuse()
        elif kind in ("yes", "change") and self.confirming:
            self.answer_design(True if kind == "yes" else request)
        elif kind == "wake":
            self.listen_now()
        elif kind == "ask" and self.get_ready():
            if state == "awake":
                self.turns += 1
                self.keep_awake()
            else:
                self.called()  # "Hey Ghost, open Word" starts a conversation too
            self.submit(request, spoken=True)

    def watch_area(self):
        found = system.monitors()
        _, x, y, w, h = found[min(self.watch_monitor, len(found) - 1)]
        return x, y, x + w, y + h

    def ring(self, note):
        """A timer went off: shown for a minute and said out loud, unless Ghost was told to be quiet.
        It waits while Ghost is busy or asking something, so as not to get in the way."""
        if self.task or self.dock.kind in ("question", "prompt", "settings", "listening"):
            self.root.after(2000, lambda: self.ring(note))  # once the user is done with Ghost
            return
        self.flash(note, 60000)
        self.prioritize()
        if self.talk is not False:
            self.speaker.say(note)

    def say(self, task, text, then=None):
        """Say it out loud if the user talks to Ghost, or always wants to hear it."""
        if self.talk or (self.talk is None and task.spoken):
            self.speaker.say(text, then)
            return True
        return False

    # Without its name Ghost goes on listening for at most this many requests in a row, or this long
    # since its name was last said, so that a television cannot keep the conversation going.
    MOST_TURNS, LONGEST_AWAKE = 15, 15 * 60

    def awake(self):
        """Listening without its name: until the user has been quiet for a while (settings, "awake")."""
        now = time.monotonic()
        return (self.ears.running and now < self.awake_until and self.turns < self.MOST_TURNS
                and now - self.woken < self.LONGEST_AWAKE)

    def called(self):
        """The user said Ghost's name: a new conversation."""
        self.woken, self.turns = time.monotonic(), 0
        self.keep_awake()

    def keep_awake(self):
        self.awake_until = time.monotonic() + settings.get("awake")

    def go_on(self, finished):
        """After a spoken answer the user can just go on talking, until they are quiet for a while."""
        if finished and self.awake() and not self.task and self.dock.kind in ("note", "rest"):
            self.keep_awake()
            self.listen_now("Anything else?", show=3)

    def listen_now(self, text="I'm listening...", show=6):
        """Heard its name: whatever is said next is a request, and the next ones too while the user goes on."""
        if not self.get_ready():
            return
        called = text == "I'm listening..."
        if called:
            self.called()
        self.dock.show("listening", lambda f: self.label(f, text, 12).pack(
            padx=(0, self.dock.px(120))))
        if called:
            self.prioritize()  # the user just called Ghost; "Anything else?" may stay out of the way
        self.shown_until = time.monotonic() + show
        self.fall_asleep()

    def fall_asleep(self, now=False):
        """The listening card goes after a few seconds; listening itself only once the user is quiet."""
        if now:
            self.awake_until = 0
            if not self.task:
                self.flash(f'Okay. Say "{settings.get("name")}" when you need me', 2500)
            return
        if self.dock.kind != "listening":
            return
        if time.monotonic() > self.shown_until and not self.ears.hearing:
            self.dock.rest()
        else:
            self.root.after(200, self.fall_asleep)

    def prioritize(self):
        """Something the user has to see: the dock shows even where it would otherwise keep out of the way."""
        getattr(self.dock, "prioritize", lambda: None)()

    def stop_task(self):
        self.speaker.quiet()
        self.stop_pointing(False)
        if not self.task:
            if self.dock.kind in ("note", "question"):  # done reading a long answer
                self.dock.rest()
            return
        self.task.stop.set()
        self.task = None
        self.jobs.clear()
        self.flash("Stopped", 2000)

    def earlier(self, minutes=15, most=5):
        """What was asked just before, for follow-up requests. Kept in memory only."""
        if not settings.get("remember"):
            self.past.clear()
        now = time.monotonic()
        self.past = [p for p in self.past if now - p[0] < minutes * 60][-most:]
        return [p[1:] for p in self.past]

    def finish(self, note, least=5000):
        if self.task:
            self.past.append((time.monotonic(), self.task.request[:500], note[:500]))
        task, self.task = self.task, None
        if not (task and task.card):  # pictures or links stay up until the user closes them
            self.flash(note, max(least, len(note) * 70))
        spoken = bool(task and task.read_out)
        if task and not task.read_out:
            spoken = self.say(task, note, lambda finished: self.q.put(("call", lambda: self.go_on(finished))))
        if task and task.spoken:
            self.keep_awake()  # the quiet only counts from the answer on
        if not spoken:
            self.prioritize()  # the only answer is on the screen

    # ---- pictures and links ----
    def show_pictures(self, thing, found, size=150):
        """A small gallery. Each picture can be saved to Pictures, Ghost; Close forgets them all."""
        from PIL import Image

        def save(picture, button_label):
            try:
                path = pictures.save(picture, thing)
            except OSError as e:
                button_label.configure(text=f"Couldn't save: {e.strerror}")
                return
            button_label.configure(text="Saved \u2713 " + os.path.basename(path), fg=DIM, cursor="")
            button_label.unbind("<Button-1>")

        def build(f):
            self.label(f, f"What {thing} looks like", 9, DIM, bold=True).pack(anchor="w")
            grid = tk.Frame(f, bg=BODY)
            grid.pack(pady=(6, 8))
            px = self.dock.px(size)
            for n, picture in enumerate(found):
                cell = tk.Frame(grid, bg=BODY)
                cell.grid(row=n // 3, column=n % 3, padx=4, pady=4)
                image = Image.open(io.BytesIO(picture["data"]))
                image.thumbnail((px, px))
                photo = ImageTk.PhotoImage(image, master=cell)
                shown = tk.Label(cell, image=photo, bg=BODY, bd=0, cursor="hand2")
                shown.image = photo
                shown.pack()
                if picture.get("page"):
                    shown.bind("<Button-1>", lambda e, url=picture["page"]: control.open_target(url))
                link = tk.Label(cell, text="Save", bg=BODY, fg="#6ef0ff", font=system.font(9, True), cursor="hand2")
                link.pack()
                link.bind("<Button-1>", lambda e, p=picture, l=link: save(p, l))
                tk.Label(cell, text=picture.get("credit", "")[:28], bg=BODY, fg=DIM, font=system.font(7)).pack()
            row = tk.Frame(f, bg=BODY)
            row.pack(anchor="e")
            button(row, "Close", None, self.dock.rest, self.dock.s).pack()
        self.dock.show("pictures", build, clickable=True)

    def show_links(self, title, items):
        """Results to choose from: clicking one opens it in the browser."""
        from urllib.parse import urlsplit

        def build(f):
            self.label(f, title, 12).pack(anchor="w", pady=(0, 8))
            for item in items:
                host = (urlsplit(item["url"]).hostname or "").removeprefix("www.")
                row = tk.Frame(f, bg="#20222d", cursor="hand2")
                row.pack(fill="x", pady=2)
                name = tk.Label(row, text=str(item.get("title") or host)[:90], bg="#20222d", fg=TEXT, anchor="w",
                                font=system.font(10, True), justify="left", wraplength=self.dock.px(440))
                name.pack(fill="x", padx=8, pady=(5, 0))
                small = " \u00b7 ".join(x for x in (host, str(item.get("note", ""))[:120]) if x)
                where = tk.Label(row, text=small, bg="#20222d", fg=DIM, anchor="w", font=system.font(8),
                                 justify="left", wraplength=self.dock.px(440))
                where.pack(fill="x", padx=8, pady=(0, 5))
                for widget in (row, name, where):  # the real site is always shown, so a link cannot pose as another
                    widget.bind("<Button-1>", lambda e, url=item["url"]: (control.open_target(url), self.dock.rest()))
            bottom = tk.Frame(f, bg=BODY)
            bottom.pack(anchor="e", pady=(8, 0))
            button(bottom, "None of these", None, self.dock.rest, self.dock.s).pack()
        self.dock.show("links", build, clickable=True)

    # ---- pointing ----
    def start_pointing(self, x, y, label, seconds, answer=None):
        """A pulsing ring that stays on its spot, also when the window under it moves."""
        self.stop_pointing(False)
        window = system.window_at(int(x), int(y))
        self.pointing = {"x": x, "y": y, "label": label, "end": time.monotonic() + seconds, "answer": answer,
                         "window": window, "rect": system.window_rect(window) if window else None}
        system.button_down()  # forget earlier clicks
        self.ink.lift()
        self.dock.lift()
        self.keep_pointing(self.pointing)

    def keep_pointing(self, target):
        if self.pointing is not target:
            return
        x, y, now = target["x"], target["y"], time.monotonic()
        if target["window"]:
            rect, first = system.window_rect(target["window"]), target["rect"]
            if rect[2] <= rect[0] or rect[0] < -20000:  # closed or minimised
                return self.stop_pointing(False)
            x, y = x + rect[0] - first[0], y + rect[1] - first[1]
        cx, cy = system.cursor()
        if target["answer"] and system.button_down() and math.hypot(cx - x, cy - y) < self.dock.px(60):
            return self.stop_pointing(True)
        if now > target["end"]:
            return self.stop_pointing(False)
        self.draw_pointer(x - self.x0, y - self.y0, target["label"], now)
        self.root.after(45, lambda: self.keep_pointing(target))

    def draw_pointer(self, x, y, label, now):
        px, draw = self.dock.px, self.surface
        draw.delete("pointer")
        r = px(26) + px(7) * math.sin(now * 6)
        for size, color, width in ((r + px(3), "#14151c", px(7)), (r + px(3), "#6ef0ff", px(4))):
            draw.create_oval(x - size, y - size, x + size, y + size, fill="", outline=color, width=width, tags="pointer")
        above = y > px(130)  # the arrow comes from where there is room
        way = -1 if above else 1
        tip, tail = y + way * (r + px(8)), y + way * (r + px(48))
        for color, width in (("#14151c", px(9)), ("#6ef0ff", px(5))):
            draw.create_line(x, tail, x, tip, fill=color, width=width, capstyle="round", joinstyle="round", tags="pointer")
            draw.create_line(x - px(9), tip + way * px(10), x, tip, x + px(9), tip + way * px(10), fill=color, width=width,
                             capstyle="round", joinstyle="round", tags="pointer")
        if label:
            half = len(label) * px(5) + px(14)
            cx, cy = min(max(x, half + px(6)), self.w - half - px(6)), tail + way * px(20)
            draw.create_rectangle(cx - half, cy - px(15), cx + half, cy + px(15), fill="#14151c", outline="#6ef0ff",
                                  width=2, tags="pointer")
            draw.create_text(cx, cy, text=label, fill="#f2f3f7", font=(system.font(10)[0], -px(15), "bold"), tags="pointer")

    def stop_pointing(self, clicked):
        target, self.pointing = self.pointing, None
        if target:
            self.surface.delete("pointer")
            if target["answer"]:
                target["answer"](clicked)

    def quit(self):
        self.watcher.end()
        self.devices.end()
        self.speaker.quiet()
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

    def open_question(self, question, answer, detail="", frames=None):
        shown = time.monotonic()
        self.confirming = frames is not None

        def choose(yes):
            if yes and time.monotonic() - shown < 0.8:
                return  # a click already on its way when the card popped up
            self.confirming = False
            self.speaker.quiet()
            self.show_status("Going on" if yes else "Okay" if frames else "Okay, not doing that")
            answer(yes)

        self.refuse, self.answer_design = lambda: choose(False), choose

        def build(f):
            self.label(f, "Is this what you mean?" if frames else "Is this okay?", 9, "#ffc861", bold=True).pack(anchor="w")
            self.label(f, question, 12).pack(anchor="w", pady=(2, 12))
            if detail:  # exactly what will happen, letter for letter
                family = tkinter.font.nametofont("TkFixedFont").actual("family")
                tk.Label(f, text=detail, bg="#20222d", fg=TEXT, font=(family, system.font(9)[1]), justify="left",
                         anchor="w", padx=self.dock.px(10), pady=self.dock.px(6)).pack(fill="x", pady=(0, 12))
            if frames:
                picture = tk.Label(f, bg=BODY, bd=0)
                picture.pack(pady=(0, 8))
                self.turn_around(picture, frames, 0)
            row = tk.Frame(f, bg=BODY)
            row.pack(anchor="e")
            px = self.dock.s
            self.no = button(row, "Not quite" if frames else "No", None, lambda: choose(False), px)
            self.yes = button(row, "Yes, that's it" if frames else "Yes, do it", ASKING, lambda: choose(True), px)
            self.no.pack(side="left", padx=(0, 8))
            self.yes.pack(side="left")
        # Mouse only and never focused, so a stray Enter cannot approve anything.
        self.dock.show("question", build, asking=True, clickable=True)

    def turn_around(self, picture, frames, n):
        """Show the design being put together part by part, then turning. More frames may still arrive."""
        if not picture.winfo_exists():
            return
        steps, views = frames
        frame = steps[n] if n < len(steps) else views[(n - len(steps)) % len(views)] if views else steps[-1]
        picture.image = ImageTk.PhotoImage(frame, master=picture)
        picture.configure(image=picture.image)
        self.root.after(170 if n < len(steps) else 90, lambda: self.turn_around(picture, frames, n + 1))

    def get_ready(self):
        """Can Ghost take a request now? Also moves the dock to where the user is."""
        if self.task:
            return False  # the dock is already showing what Ghost is doing
        if not self.can_stop:
            self.flash(system.cannot_control() or f"Another app is using {system.CHORD}+X, my stop key, so I "
                       "won't take control. Close that app and restart me.", 8000)
            return False
        self.set_mode(False)
        self.speaker.quiet()
        if self.dock.kind == "settings":
            self.close_settings()  # Claude has no business there
        elif self.dock.kind != "prompt":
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
            more = self.label(row, "Settings", 9, "#6ef0ff")
            more.configure(cursor="hand2")
            more.bind("<ButtonRelease-1>", lambda e: self.open_settings())
            more.pack(side="right", padx=(px(12), 0))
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
        current = {"prompt": self.entry, "settings": self.panel and self.panel.focus}.get(self.dock.kind)
        if entry is not current or not entry.winfo_exists():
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

    # ---- settings ----
    def open_settings(self, tab="claude", window=None):
        if self.task:
            return  # not while Ghost has the mouse
        if self.dock.kind == "settings":
            return self.close_settings()
        self.set_mode(False)
        self.speaker.quiet()
        if window:
            self.user_window = window
        elif self.dock.kind != "prompt":
            self.user_window = system.foreground()
            self.monitor = control.active_monitor()
            self.dock.set_monitor(self.monitor)
        self.panel = Panel(self, tab)

    def close_settings(self):
        if self.dock.kind == "settings":
            self.dock.rest()
            if self.user_window:
                system.focus(self.user_window)

    def download_speech(self):
        """Fetch the speech model once, then start listening. Works on while the settings are closed."""
        if self.downloading:
            return
        self.downloading = True

        def work():
            try:
                download()
                problem = ""
            except Exception as e:
                problem = f"I couldn't download it ({type(e).__name__}). Check your internet connection and try again"
            self.q.put(("call", lambda: self.speech_arrived(problem)))
        threading.Thread(target=work, daemon=True).start()

    def speech_arrived(self, problem):
        self.downloading = False
        if self.dock.kind == "settings":
            self.panel.speech_arrived(problem)
        elif not self.task and self.dock.kind in ("rest", "note"):
            self.flash(problem or "I can hear you now", 6000)
        if not problem and settings.get("mic") and not self.ears.running:
            self.ears.start()

    def use_settings(self, changed=("mic", "talk", "devices")):
        """Bring what is already running in line with these settings. The others are looked up when needed."""
        voice.set_name(settings.get("name"))
        if "talk" in changed:
            self.talk = {"always": True, "never": False}.get(settings.get("talk"))
        if "devices" in changed:
            self.devices.start() if settings.get("devices") else self.devices.end()
        # Only when it was about the microphone: it may be off for now with the shortcut.
        if "mic" in changed and self.ears.running != settings.get("mic"):
            self.ears.start() if settings.get("mic") else self.ears.close()

    def submit(self, text, spoken=False):
        text = text.strip()
        self.close_prompt()
        if not text:
            return
        command = commands.parse(text, spoken)
        if command and command.name == "settings":
            return self.open_settings(window=self.user_window)
        problem = system.cannot_control()
        if problem and not (command and command.name in commands.HARMLESS):
            self.flash(problem + '. Say "help" for what I can do.', 10000)
            return
        self.task = Task(self, text, self.monitor, command, spoken)
        if spoken:
            # Show what was heard for a moment, in time to stop a misheard request.
            def build(f):
                self.label(f, f"\u201c{text}\u201d", 12).pack(anchor="w")
                self.label(f, f'Say "stop" or press {system.CHORD}+X to cancel', 9, DIM).pack(anchor="w")
            self.dock.show("heard", build)
            self.prioritize()  # a misheard request must be seen in time to stop it
        else:
            self.show_status("On it" if command else "Thinking")
        task = self.task
        # Typed: just let the app underneath come back to the front first.
        wait = 200 if not spoken else 600 if command and command.quick else 1800
        self.root.after(wait, lambda: self.task is task and task.thread.start())

    # ---- new devices ----
    def new_device(self, device):
        """Called on the thread that watches the devices. The user decides on a card."""
        study = devices.worth_study(device) and settings.sign_in() is not None
        self.q.put(("call", lambda: self.ask_device(device, study)))

    def ask_device(self, device, study):
        """Ask when the user is free, or at once if it looks dangerous. No answer is not a yes."""
        if not self.devices.on or not self.devices.present(device) or self.devices.memory.state(device) in ("yes", "no"):
            return
        danger = any(level == 2 for level, _ in device.get("trouble") or [])
        watching = self.dock.kind == "rest" and self.dock.blocked and not danger  # a film or a game
        if self.task or watching or self.dock.kind in ("question", "prompt", "settings", "listening", "pictures", "links"):
            self.root.after(2000, lambda: self.ask_device(device, study))
            return
        question, detail = devices.card(device, study)
        window = system.foreground()

        def answer(yes):
            self.root.after_cancel(timer)
            if window:
                system.focus(window)
            try:
                self.devices.answer(device, yes)
            except OSError as e:
                return self.flash(f"I couldn't save that: {e.strerror}", 6000)
            self.device_answered(device, yes, study)
        self.open_question(question, answer, spell_out(detail, most=16))
        card = self.dock.content
        # Left alone, it goes away. Ghost asks again when it needs the device or when it is connected again.
        timer = self.root.after(120_000, lambda: self.dock.content is card and self.dock.rest())
        if self.talk:
            self.speaker.say(question)

    def device_answered(self, device, yes, study):
        name = devices.title(device)
        if device["how"] == "your network":
            return self.flash(f"I'll tell you when something new joins {name}" if yes else "Okay, I won't look at this network", 6000)
        if not yes:
            return self.flash(f"Okay, I won't use {name}. Say \"allow {name}\" if you change your mind", 6000)
        can = devices.abilities(device)
        self.flash(f"{name} is ready. " + ("Finding out how it works..." if study else f"I can {can[0]}" if can else ""), 7000)
        if study:
            threading.Thread(target=self.learn_device, args=(device,), daemon=True).start()
        if device.get("folders"):
            threading.Thread(target=self.scan_device, args=(device,), daemon=True).start()

    def learn_device(self, device):
        try:
            text = study(self.make_client(), device)
            self.devices.learned(device, text)
            note = f"I looked up {devices.title(device)}. " + " ".join(text.split())[:350]
        except Exception as e:
            note = f"I couldn't look up {devices.title(device)}: {explain(e)}"
        self.tell_later(note)

    def scan_device(self, device):
        def check():
            if not self.devices.on or not self.devices.present(device):
                raise Stopped()
        try:
            results = [system.scan(folder, check) for folder in device["folders"]]
        except (Stopped, OSError):
            return
        if False in results:
            self.tell_later(f"Danger: your virus scanner found something on {devices.title(device)}. Don't open anything on it. "
                            "I removed nothing: open your security app to deal with it", True)
        elif all(results):
            self.tell_later(f"Your virus scanner found nothing on {devices.title(device)}")

    def tell_later(self, note, urgent=False):
        """Show it once Ghost is free. From any thread."""
        def show():
            if self.task or self.dock.kind not in ("rest", "note"):
                self.root.after(2000, show)
                return
            self.flash(note, 60000 if urgent else 9000)
            if urgent:
                self.prioritize()
                if self.talk is not False:
                    self.speaker.say(note)
        self.q.put(("call", show))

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

def main():
    app = Ghost()
    if "--demo" in sys.argv:  # draws a sample without calling the API
        app.root.after(500, lambda: app.start_drawing(DEMO))
    app.run()


if __name__ == "__main__":
    main()
