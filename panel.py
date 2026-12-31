"""
panel.py - Ghost's settings, shown in the dock. Every change counts at once and is saved by settings.py.
"""

import os
import re
import threading
import tkinter as tk

import control
import settings
import system
import voice
from dock import BODY, CALM, DIM, TEXT, button

FIELD = "#20222d"
GOOD, BAD = "#60f0a0", "#ff9a7a"
KEY_PAGE = "https://platform.claude.com/keys/api-keys"
TABS = (("claude", "Claude"), ("voice", "Voice"), ("more", "More"))


class Panel:
    def __init__(self, app, tab="claude"):
        self.app, self.tab = app, tab
        self.px = app.dock.px
        self.signed_in = "?"  # until the password store has answered
        self.voices = [("", "Automatic")]
        self.speech = True  # is the speech model here?
        self.message = ("", DIM)
        self.typing_key = self.sure = None
        self.focus = None
        app.dock.show("settings", self.build, clickable=True, focus=True)
        app.take_keyboard(self.focus)
        self.later(settings.sign_in, self.got_sign_in)
        self.later(system.voices, self.got_voices)
        self.later(voice.downloaded, self.got_speech)

    def later(self, work, then):
        """Do something slow on another thread, then continue here if the panel is still open."""
        def run():
            try:
                result = work()
            except Exception as e:
                result = e
            self.app.q.put(("call", lambda: self.frame.winfo_exists() and then(result)))
        threading.Thread(target=run, daemon=True).start()

    def got_sign_in(self, found):
        self.signed_in = found
        self.show()
        self.app.take_keyboard(self.focus)  # the box for the key has only just appeared

    def got_voices(self, found):
        if not isinstance(found, Exception):
            self.voices = [("", "Automatic"), *found]
        if self.tab == "voice":
            self.show()

    def got_speech(self, here):
        self.speech = here is True
        if self.tab == "voice":
            self.show()

    def speech_arrived(self, problem):
        self.speech = not problem
        self.say(problem or "I can hear you now", BAD if problem else GOOD)

    # -- building blocks --
    def build(self, frame):
        self.frame = tk.Frame(frame, bg=BODY, width=self.px(570), height=self.px(312))
        self.frame.pack_propagate(False)  # one size for all tabs, so the dock holds still
        self.frame.pack()
        frame.winfo_toplevel().bind("<Escape>", lambda e: self.app.close_settings())
        self.show()

    def show(self, tab=None):
        """Draw the current tab, or go to another one."""
        if tab:
            self.tab, self.message, self.typing_key, self.sure = tab, ("", DIM), None, None
        typed = self.entry.get() if getattr(self, "entry", None) and self.entry.winfo_exists() and not tab else ""
        old, self.entry = self.frame.winfo_children(), None
        page = tk.Frame(self.frame, bg=BODY)
        page.place(x=0, y=0, relwidth=1, relheight=1)
        top = tk.Frame(page, bg=BODY)
        top.pack(fill="x", pady=(0, self.px(12)))
        for name, title in TABS:
            self.button(top, title, lambda n=name: self.show(n), name == self.tab)
        self.button(top, "Done", self.app.close_settings, side="right")
        getattr(self, "tab_" + self.tab)(page)
        text, color = self.message
        self.app.label(page, text, 9, color).pack(side="bottom", anchor="w")
        if self.entry and typed:
            self.entry.delete(0, "end")
            self.entry.insert(0, typed)
        self.focus = self.entry or page
        self.focus.focus_set()
        for widget in old:
            widget.destroy()

    def button(self, parent, text, command, on=False, side="left"):
        made = button(parent, text, CALM if on else None, command, self.app.dock.s * .8)
        made.pack(side=side, padx=(0, self.px(6)) if side == "left" else (self.px(6), 0))
        return made

    def row(self, page, title):
        row = tk.Frame(page, bg=BODY)
        row.pack(fill="x", pady=self.px(4))
        name = tk.Frame(row, bg=BODY, width=self.px(116), height=self.px(28))
        name.pack_propagate(False)
        name.pack(side="left")
        self.app.label(name, title, 10, DIM).pack(side="left")
        return row

    def choose(self, page, title, name, options):
        """A row of buttons, one of which is on."""
        row = self.row(page, title)
        for value, text in options:
            self.button(row, text, lambda v=value: self.change(name, v), settings.get(name) == value)

    def field(self, row, hidden=False):
        self.entry = tk.Entry(row, font=system.font(11), bg=FIELD, fg=TEXT, bd=0, insertbackground="#6ef0ff",
                              insertwidth=2, relief="flat", highlightthickness=self.px(5), highlightbackground=FIELD,
                              highlightcolor=FIELD, selectbackground="#7c5cff", show="\u2022" if hidden else "")
        return self.entry

    def say(self, text, color=DIM):
        self.message = text, color
        self.show()

    def change(self, name, value):
        try:
            settings.change(name, value)
        except OSError as e:  # it still counts until Ghost is closed
            self.message = f"I couldn't save that: {e.strerror}", BAD
        else:
            self.message = "", DIM
        self.app.use_settings([name])
        self.show()

    def twice(self, what, warning, action):
        """For what cannot be undone: the first click only warns."""
        if self.sure != what:
            self.sure = what
            return self.say(warning, BAD)
        self.sure = None
        action()

    # -- Claude --
    def tab_claude(self, page):
        row = self.row(page, "API key")
        if self.signed_in == "?":
            self.app.label(row, "Looking...", 10, DIM).pack(side="left")
        elif self.signed_in and not self.typing_key:
            text = "Saved in " + settings.STORE if self.signed_in == "key" else "Signed in outside these settings"
            self.app.label(row, text, 10, GOOD).pack(side="left", padx=(0, self.px(12)))
            if self.signed_in == "key":
                self.button(row, "Remove", lambda: self.twice("key", "Click Remove again to delete the key from this "
                                                              "computer", self.remove_key), side="right")
            self.button(row, "Change" if self.signed_in == "key" else "Use a key", self.new_key, side="right")
        else:
            self.button(row, "Save", self.save_key, True, side="right")
            self.button(row, "Paste", self.paste_key, side="right")
            self.field(row, hidden=True).pack(side="left", fill="x", expand=True)
            self.entry.bind("<Return>", lambda e: self.save_key())
        hint = self.row(page, "")
        self.app.label(hint, "Ghost needs a key for everything beyond its built-in commands.", 9, DIM).pack(side="left")
        link = self.app.label(hint, "Get one", 9, "#6ef0ff")
        link.configure(cursor="hand2")
        link.pack(side="left", padx=self.px(5))
        link.bind("<ButtonRelease-1>", lambda e: self.get_key())
        self.choose(page, "Model", "model", [(name, text) for name, (text, _) in settings.MODELS.items()])
        about = self.row(page, "")
        self.app.label(about, settings.MODELS[settings.get("model")][1], 9, DIM).pack(side="left")
        self.choose(page, "Thinking", "effort", [("low", "Quick"), ("medium", "Balanced"), ("high", "Thorough")])
        self.choose(page, "Give up after", "steps", [(n, f"{n} steps") for n in settings.CHOICES["steps"]])

    def get_key(self):
        self.app.close_settings()
        control.open_target(KEY_PAGE)

    def new_key(self):
        self.typing_key = True
        self.say("")
        self.app.take_keyboard(self.focus)

    def paste_key(self):
        try:
            text = self.frame.clipboard_get()
        except tk.TclError:
            text = ""
        if not text.strip():
            return self.say("Nothing is copied", BAD)
        self.entry.delete(0, "end")
        self.entry.insert(0, "".join(text.split())[:500])

    def save_key(self):
        value = "".join(self.entry.get().split())
        if not value:
            return self.say("Paste your key first", BAD)

        def work():
            fine, text = settings.check_key(value)
            if fine:
                settings.save_key(value)
            return fine, text
        self.say("Checking the key...")
        self.later(work, self.key_checked)

    def key_checked(self, result):
        if isinstance(result, Exception):
            return self.say(str(result) if isinstance(result, OSError) else f"I couldn't save it in {settings.STORE}", BAD)
        fine, text = result
        if fine:
            self.entry = self.typing_key = None  # what was typed is not needed any more
            self.signed_in = "key"
        self.say(text, GOOD if fine else BAD)

    def remove_key(self):
        def done(result):
            if isinstance(result, Exception):
                return self.say(f"I couldn't remove it from {settings.STORE}", BAD)
            self.signed_in = result
            self.say("Removed from this computer. To end the key itself, delete it on Claude's website")
        self.later(lambda: (settings.remove_key(), settings.sign_in())[1], done)

    # -- Voice --
    def tab_voice(self, page):
        self.choose(page, "\u201cHey Ghost\u201d", "mic", [(True, "Listen"), (False, "Microphone off")])
        if not self.speech:
            row = self.row(page, "")
            if self.app.downloading:
                self.app.label(row, "Downloading. This can take a few minutes; you can close this.", 9, GOOD).pack(side="left")
            else:
                self.button(row, "Download speech model", self.download, True)
                self.app.label(row, "484 MB, once. I need it to hear you.", 9, DIM).pack(side="left", padx=self.px(4))
        row = self.row(page, "My name")
        self.button(row, "Save", self.save_name, True, side="right")
        self.field(row).pack(side="left", fill="x", expand=True)
        self.entry.insert(0, settings.get("name"))
        self.entry.bind("<Return>", lambda e: self.save_name())
        self.choose(page, "Keep listening", "awake", [(20, "20 s"), (60, "1 min"), (180, "3 min"), (600, "10 min")])
        note = self.row(page, "")
        self.app.label(note, "After my name, you can go on talking without it until you're quiet this long. "
                             '"That\'s all" ends it sooner.', 9, DIM).pack(side="left")
        self.choose(page, "Answer aloud", "talk", [("asked", "When I speak"), ("always", "Always"), ("never", "Never")])
        row = self.row(page, "Voice")
        names = [name for name, _ in self.voices]
        here = names.index(settings.get("voice")) if settings.get("voice") in names else 0

        def step(by):
            self.change("voice", names[(here + by) % len(names)])
        self.button(row, "\u2039", lambda: step(-1))
        name = tk.Label(row, text=self.voices[here][1], bg=BODY, fg=TEXT, font=system.font(10), width=24)
        name.pack(side="left", padx=(0, self.px(6)))
        self.button(row, "\u203a", lambda: step(1))
        self.button(row, "Try it", lambda: self.app.speaker.say("Hi, I'm Ghost. This is how I sound."))
        self.choose(page, "Speed", "speed", [(0.8, "Slow"), (1.0, "Normal"), (1.3, "Fast")])
        note = self.row(page, "")
        self.app.label(note, f"{system.CHORD}+M turns the microphone off and on at any time.", 9, DIM).pack(side="left")

    def download(self):
        self.app.download_speech()
        self.show()

    # -- More --
    def tab_more(self, page):
        self.choose(page, "Follow-ups", "remember", [(True, "Remember for 15 minutes"), (False, "Forget at once")])
        self.choose(page, "New devices", "devices", [(True, "Check and ask me"), (False, "Ignore")])
        row = self.row(page, "Blender")
        self.button(row, "Save", self.save_blender, True, side="right")
        self.field(row).pack(side="left", fill="x", expand=True)
        self.entry.insert(0, settings.get("blender"))
        self.entry.bind("<Return>", lambda e: self.save_blender())
        note = self.row(page, "")
        self.app.label(note, "Where the Blender program is. Leave it empty and I'll look for it.", 9, DIM).pack(side="left")
        row = self.row(page, "Start over")
        self.button(row, "Reset settings", lambda: self.twice(
            "reset", "Click Reset settings again to undo all your changes. Your API key stays", self.reset))

    def save_name(self):
        name = " ".join(self.entry.get().split())
        if not re.fullmatch(r"[A-Za-z][A-Za-z' -]{1,23}", name):
            return self.say("Use a name of 2 to 24 letters", BAD)
        self.entry = None
        self.change("name", name)
        self.say(f'Saved. Say "Hey {name}" or "{name}, ..."', GOOD)

    def save_blender(self):
        place = self.entry.get().strip().strip('"')
        if place and not (os.path.isabs(place) and os.path.isfile(place)):
            return self.say("There is no program there. Give the full path", BAD)
        self.entry = None
        self.change("blender", place)
        self.say("Saved", GOOD)

    def reset(self):
        self.entry = None
        try:
            settings.reset()
        except OSError as e:
            self.message = f"I couldn't save that: {e.strerror}", BAD
        else:
            self.message = "Everything is back to how it came", GOOD
        self.app.use_settings()
        self.show()
