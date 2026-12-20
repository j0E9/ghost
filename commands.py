"""
commands.py - what Ghost does by itself: set phrases that need no AI, no key and no internet.

parse() recognises a phrase only when it fits from start to end. Anything else, such as
"open Notepad and write a list", goes to Claude. So does a command that turns out not to
fit (NotMine), for example "open the pod bay doors".
"""

import ctypes
import os
import re
import time
from ctypes import wintypes
from typing import NamedTuple
from urllib.parse import quote_plus

import control
import reader
from control import user32

HELP = ('Without Claude I can: open apps and websites, scroll, press keys, type, copy, paste, '
        'save and undo, change the volume, play or pause, minimise, maximise or close a window, '
        'take a screenshot, read or copy the text on your screen, search Google or YouTube, '
        'and tell the time. Try "open Notepad", "type hello" or "read my screen".')


class NotMine(Exception):
    """This needs Claude after all. The message says why, for when there is no Claude."""


class Command(NamedTuple):
    name: str
    arg: object = None
    quick: bool = False  # harmless if misheard, so it starts almost at once


NUMBERS = {w: i for i, w in enumerate("one two three four five six seven eight nine ten".split(), 1)}
NUMBERS.update(once=1, twice=2)
COUNT = r"(?: (once|twice|(?:\d{1,2}|" + "|".join(list(NUMBERS)[:10]) + r") times?))?"
DOMAIN = re.compile(r"(?:https?://)?(?:[a-z0-9-]+\.)+(?:com|org|net|io|dev|ai|co|in|uk|us|edu|gov|app|tv|me|info)"
                    r"(?:/[^\s]*)?", re.I)
SITES = {"youtube": "youtube.com", "google": "google.com", "gmail": "mail.google.com",
         "github": "github.com", "wikipedia": "wikipedia.org", "google maps": "google.com/maps"}
APPS = {"vs code": "Visual Studio Code", "vscode": "Visual Studio Code", "files": "File Explorer",
        "my files": "File Explorer", "explorer": "File Explorer", "browser": "Microsoft Edge"}
SPOKEN_KEYS = {"control": "ctrl", "windows": "win", "page down": "page_down", "page up": "page_up",
               "caps lock": "caps_lock", "space bar": "space", "spacebar": "space", "back space": "backspace",
               "down arrow": "down", "up arrow": "up", "left arrow": "left", "right arrow": "right"}

# phrase -> shortcut
SHORTCUTS = {
    "copy|copy (?:this|that|it)": "ctrl+c", "paste|paste (?:this|that|it|here)": "ctrl+v",
    "cut|cut (?:this|that|it)": "ctrl+x", "undo|undo (?:this|that|it)": "ctrl+z",
    "redo|redo (?:this|that|it)": "ctrl+y", "save|save (?:this|that|it|the file|this file)": "ctrl+s",
    "select all|select everything": "ctrl+a", "(?:open )?(?:a )?new tab": "ctrl+t",
    "close (?:the |this )?tab": "ctrl+w", "next tab": "ctrl+tab", "previous tab": "ctrl+shift+tab",
    "go back": "alt+left", "go forward": "alt+right",
    "(?:refresh|reload)(?: (?:the |this )?page)?": "f5",
    "(?:scroll |go )?(?:to )?the (?:top|beginning)(?: of the page)?": "ctrl+home",
    "(?:scroll |go )?(?:to )?the (?:bottom|end)(?: of the page)?": "ctrl+end",
    "page down": "page_down", "page up": "page_up",
}
# phrase -> virtual keys for Windows itself, whatever app is in front
SYSTEM_KEYS = {
    "(?:turn )?(?:the )?volume up|turn (?:the volume|it) up|louder": ("Volume up", [0xAF] * 5),
    "(?:turn )?(?:the )?volume down|turn (?:the volume|it) down|quieter": ("Volume down", [0xAE] * 5),
    # The mute key is a switch. Volume up always unmutes, so start from there.
    "mute|mute (?:the )?(?:sound|volume|pc|computer)": ("Muted", [0xAF, 0xAE, 0xAD]),
    "unmute|unmute (?:the )?(?:sound|volume|pc|computer)": ("Sound on", [0xAF, 0xAE]),
    "(?:play|pause|resume)(?: (?:the |this )?(?:music|song|video))?": ("Pressed play / pause", [0xB3]),
    "(?:next|skip)(?: (?:the |this )?(?:song|track))": ("Next track", [0xB0]),
    "previous (?:song|track)": ("Previous track", [0xB1]),
}
WINDOW = {
    "minimi[sz]e": "minimise", "maximi[sz]e": "maximise", "restore": "restore", "close": "close",
}


def count_of(text):
    if not text:
        return 1
    word = text.split()[0]
    return min(int(word) if word.isdigit() else NUMBERS[word], 20)


def parse_press(text):
    """'control shift t' -> 'ctrl+shift+t', or None when it is not just keys."""
    text = re.sub(r"^(?:the )|(?: keys?)$", "", text)
    for said, key in SPOKEN_KEYS.items():
        text = re.sub(rf"\b{said}\b", key, text)
    parts = [p for p in re.split(r"\s*\+\s*|\s+and\s+|\s+plus\s+|\s+", text) if p]
    modifiers, last = parts[:-1], parts[-1:]
    if not last or any(p not in control.MODIFIERS for p in modifiers):
        return None
    if not (last[0] in control.KEYS or last[0] in control.MODIFIERS or re.fullmatch(r"[a-z0-9]", last[0])):
        return None
    try:
        control.parse_keys("+".join(parts))
    except ValueError:
        return None  # includes Ghost's own hotkeys
    return "+".join(parts)


def parse_type(text, spoken):
    """What to type, word for word, or None if it may be a job for Claude."""
    found = re.fullmatch(r"type (?:out )?(exactly )?(.+)", text, re.I | re.S)
    if not found:
        return None
    exact, what = found.groups()
    quoted = re.fullmatch(r"[\"'\u201c\u2018](.+)[\"'\u201d\u2019]\.?", what, re.S)
    if quoted:
        return quoted[1]
    if not exact and (re.match(r"(?:an?|the|my|some|in|into)\b", what, re.I)
                      or re.search(r"\b(?:and|then) (?:press|hit|click|send|save|open)\b"
                                   r"|\b(?:in|into|on) (?:the |my )?[\w+]+(?: \w+)?[.!]?$", what, re.I)):
        return None  # "type a poem", "type hello and press enter", "type hi in Notepad"
    if spoken and re.fullmatch(r"[^.!?]+\.", what):
        what = what[:-1]  # Whisper ends most sentences with a full stop
    return what


def parse(text, spoken=False):
    text = re.sub(r"^(?:please|can you|could you|would you|will you)\b[\s,]*", "", text.strip(), flags=re.I)
    if re.match(r"type\b", text, re.I):
        what = parse_type(text, spoken)
        return Command("type", what) if what else None
    said = re.sub(r"\s+", " ", re.sub(r"[\s,]*\b(?:please|for me|now)?[\s.!?]*$", "", text, flags=re.I))
    low = re.sub(r"(?<=\w),(?= )", "", said.lower())
    if not low:
        return None

    def fits(pattern):
        return re.fullmatch(pattern, low)

    if fits(r"help|what can you do|what can i say"):
        return Command("help", quick=True)
    if fits(r"what time is it|what(?:'s| is) the time|(?:tell me )?the time"):
        return Command("time", quick=True)
    if fits(r"what(?:'s| is) (?:the date|today'?s date|the date today)|what day is it(?: today)?"):
        return Command("date", quick=True)
    if fits(r"(?:clear|erase|remove) (?:the |my |all |all the )?(?:screen|drawings?|ink)"):
        return Command("clear", quick=True)
    if fits(r"(?:take |make )?(?:a )?screenshot"):
        return Command("screenshot", quick=True)
    if found := fits(r"(read|copy) (?:all )?(?:the |my )?(?:text (?:on|from|in) )?(?:the |my |this )?(screen|window)"):
        return Command("read_" + found[2] if found[1] == "read" else "copy_" + found[2], quick=found[1] == "read")
    if found := fits(r"scroll (up|down|left|right)(?: (a little|a bit|a lot))?" + COUNT):
        amount = {"a little": 2, "a bit": 2, "a lot": 15}.get(found[2], 6) * count_of(found[3])
        return Command("scroll", (found[1], amount), True)
    for phrase, (note, keys) in SYSTEM_KEYS.items():
        if fits(phrase):
            return Command("system_keys", (note, keys), True)
    for phrase, keys in SHORTCUTS.items():
        if fits(phrase):
            return Command("key", (keys, 1))
    if fits(r"(?:show|go to) (?:the |my )?desktop"):
        return Command("system_keys", ("Here's your desktop", "win+d"))
    if fits(r"switch (?:windows?|apps?)"):
        return Command("system_keys", ("Switched", "alt+tab"))
    for verb, action in WINDOW.items():
        if fits(verb + r" (?:the |this |my )?(?:current )?(?:window|app)"):
            return Command("window", action)
    if found := fits(r"(?:press|hit) (.+?)" + COUNT):
        keys = parse_press(found[1])
        return Command("key", (keys, count_of(found[2]))) if keys else None
    if found := re.fullmatch(r"google (.+)|search (?:google|the web|online|the internet) for (.+)", said, re.I):
        if not re.match(r"(?:maps|chrome|drive|docs|sheets|calendar)\b", found[1] or "", re.I):
            return Command("visit", "https://www.google.com/search?q=" + quote_plus(found[1] or found[2]))
    if found := re.fullmatch(r"search youtube for (.+)", said, re.I):
        return Command("visit", "https://www.youtube.com/results?search_query=" + quote_plus(found[1]))
    if found := re.fullmatch(r"(open|launch|start|go to)(?: up)? (?:the |my )?(.+?)(?: (?:app|website))?", said, re.I):
        verb, target = found[1].lower(), found[2]
        site = re.sub(r" dot ", ".", target, flags=re.I)
        if DOMAIN.fullmatch(site):
            return Command("visit", site if "://" in site else "https://" + site)
        if verb == "go to":
            return Command("visit", "https://" + SITES[target.lower()]) if target.lower() in SITES else None
        if len(target) <= 40 and not re.search(r",|\b(?:and|then|to|in|with|for)\b", target, re.I):
            return Command("open", target)
    return None


# ---- Doing it ------------------------------------------------------------
user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]


def front_window():
    """The window the user is working in. Never the desktop, the taskbar or Ghost."""
    hwnd = user32.GetForegroundWindow()
    name = ctypes.create_unicode_buffer(64)
    pid = wintypes.DWORD()
    if hwnd:
        user32.GetClassNameW(hwnd, name, 64)
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    if not hwnd or pid.value == os.getpid() or name.value in (
            "Progman", "WorkerW", "Shell_TrayWnd", "Shell_SecondaryTrayWnd"):
        raise ValueError("No window is in front. Click the one you mean, then ask again")
    return hwnd


def window_area(hwnd, desktop):
    """The part of a window that is on this monitor: (left, top, right, bottom)."""
    r = wintypes.RECT()
    user32.GetWindowRect(hwnd, ctypes.byref(r))
    box = (max(r.left, desktop.left), max(r.top, desktop.top),
           min(r.right, desktop.left + desktop.mw), min(r.bottom, desktop.top + desktop.mh))
    if box[2] - box[0] < 8 or box[3] - box[1] < 8:
        raise ValueError("I can't see that window on this screen")
    return box


def open_app(target):
    name = APPS.get(target.lower(), target)
    try:
        found = control.find_app(name, control.installed_apps())
        # "it" is inside "Git GUI"; only whole words count.
        if not re.search(rf"(?<!\w){re.escape(name)}(?!\w)", found, re.I):
            raise ValueError(f"I couldn't find an app called {target!r}")
    except ValueError as e:
        if target.lower() in SITES:
            return control.open_target("https://" + SITES[target.lower()])
        close = str(e).partition("Closest: ")[2]
        raise NotMine(f"I couldn't find one app called \u201c{target}\u201d"
                      + (f" (close: {close})" if close and close != "nothing similar" else ""))
    return control.open_target(found)


def pictures_folder():
    buf = ctypes.create_unicode_buffer(260)
    ctypes.windll.shell32.SHGetFolderPathW(None, 0x27, None, 0, buf)  # CSIDL_MYPICTURES
    return buf.value or os.path.expanduser("~")


def run(command, desktop, ui):
    """Carry out a Command on the task's thread. Returns the note for the user."""
    name, arg, _ = command
    desktop.check()

    def act(action, args):
        gate = desktop.needs_approval(action, args)
        if gate and not ui.approve(gate[1]):
            raise PermissionError("Okay, I left it alone")
        desktop.perform(action, args)

    if name == "help":
        return HELP
    if name == "time":
        return "It's " + time.strftime("%I:%M %p").lstrip("0")
    if name == "date":
        return "It's " + time.strftime("%A, %d %B %Y").replace(" 0", " ")
    if name == "clear":
        ui.clear()
        return "Cleared"
    if name == "open":
        return open_app(arg)
    if name == "visit":
        control.open_target(arg)
        return "Opened " + arg.split("//")[1].split("/")[0]
    if name == "type":
        front_window()
        act("type", {"text": arg})
        return "Typed"
    if name == "key":
        front_window()
        act("key", {"text": arg[0], "repeat": arg[1]})
        return "Pressed " + arg[0].replace("_", " ") + (f" {arg[1]} times" if arg[1] > 1 else "")
    if name == "system_keys":
        note, keys = arg
        if isinstance(keys, str):
            desktop.perform("key", {"text": keys})
        else:
            for vk in keys:
                desktop.check()
                with control.Held([vk]):
                    time.sleep(0.02)
                desktop.sleep(0.03)
        return note
    if name == "scroll":
        direction, amount = arg
        hwnd = front_window()
        # The wheel goes to whatever is under the mouse, so it has to be over the right window.
        if user32.GetAncestor(user32.WindowFromPoint(wintypes.POINT(*control.cursor_position())), 2) != hwnd:
            x0, y0, x1, y1 = window_area(hwnd, desktop)
            user32.SetCursorPos((x0 + x1) // 2, (y0 + y1) // 2)
            desktop.sleep(0.05)
        desktop.perform("scroll", {"scroll_direction": direction, "scroll_amount": amount})
        return "Scrolled " + direction
    if name == "window":
        hwnd = front_window()
        if arg == "close":
            gate = desktop.needs_approval("key", {"text": "alt+f4"})
            if gate and not ui.approve(gate[1]):
                raise PermissionError("Okay, I left it alone")
            user32.PostMessageW(hwnd, 0x0010, 0, 0)  # WM_CLOSE: the app can still ask to save
            return "Asked the window to close"
        user32.ShowWindow(hwnd, {"minimise": 6, "maximise": 3, "restore": 9}[arg])
        return arg.capitalize() + "d"
    screen = (desktop.left, desktop.top, desktop.left + desktop.mw, desktop.top + desktop.mh)
    if name == "screenshot":
        folder = os.path.join(pictures_folder(), "Screenshots")
        os.makedirs(folder, exist_ok=True)
        path = os.path.join(folder, time.strftime("Ghost %Y-%m-%d %H.%M.%S.png"))
        control.grab(screen).save(path)
        return "Saved to Pictures, Screenshots: " + os.path.basename(path)
    if name in ("read_screen", "read_window", "copy_screen", "copy_window"):
        action, what = name.split("_")
        area = screen if what == "screen" else window_area(front_window(), desktop)
        text = "\n".join(line.text for line in reader.read(control.grab(area)))
        desktop.check()
        if not text:
            return "I couldn't find any text there"
        if action == "copy":
            ui.copy(text)
            words = len(text.split())
            return f"Copied {words} word{'s' * (words != 1)} from the {what}"
        flat = " ".join(text.split())
        return flat if len(flat) <= 500 else flat[:500] + f'\u2026 Say "copy my {what}" for all of it.'
    raise ValueError(f"Unknown command: {name}")
