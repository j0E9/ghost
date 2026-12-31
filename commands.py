"""
commands.py - what Ghost does by itself: set phrases that need no AI, no key and no internet.

parse() recognises a phrase only when it fits from start to end. Anything else, such as
"open Notepad and write a list", goes to Claude. So does a command that turns out not to
fit (NotMine), for example "open the pod bay doors".
"""

import os
import random
import re
import time
from typing import NamedTuple
from urllib.parse import quote_plus

import control
import devices
import files
import music
import notes
import pictures
import quick_math
import psutil
import reader
import routines
import system
import timers

HELP = ('Without Claude I can: open apps and websites, scroll, press keys, type, copy, paste, '
        'save and undo, change the volume, play or pause, minimise, maximise or close a window, '
        'take a screenshot, read or copy the text on your screen, search Google or YouTube, '
        'do simple sums and unit conversions, set timers and reminders, find and open your files, read things out loud, show you pictures of anything, watch a film with you so you can ask what just happened, play your music and make playlists, keep notes and lists, run your own routines, flip a coin, list and check connected devices, check the battery and tell the time. Say "settings" to change how I work. Try "open Notepad", "type hello" or "read my screen".')


# These work even where Ghost may not control other apps (see system.cannot_control).
HARMLESS = {"help", "time", "date", "math", "clear", "open", "visit", "media", "talk", "timer", "note", "routine", "chance", "battery", "find", "music", "pictures", "devices"}


class NotMine(Exception):
    """This needs Claude after all. The message says why, for when there is no Claude."""


class Command(NamedTuple):
    name: str
    arg: object = None
    quick: bool = False  # harmless if misheard, so it starts almost at once


# what the user calls a file -> the endings it may have (None: any file or folder)
KINDS = {"file": None, "folder": None, "document": {".pdf", ".doc", ".docx", ".odt", ".rtf", ".txt", ".md", ".xls",
                                                   ".xlsx", ".csv", ".ods", ".ppt", ".pptx", ".odp", ".epub"},
         "photo": {".png", ".jpg", ".jpeg", ".gif", ".bmp", ".webp", ".heic", ".tif", ".tiff"},
         "video": {".mp4", ".mkv", ".mov", ".avi", ".webm", ".wmv", ".m4v"},
         "song": {".mp3", ".wav", ".flac", ".m4a", ".ogg", ".wma", ".aac"}}
KIND_WORDS = {"picture": "photo", "image": "photo", "movie": "video", "film": "video", "track": "song",
              "music": "song", "pdf": "document"}
_KIND = r"(?P<k>file|folder|document|photo|picture|image|video|movie|film|song|track|pdf)s?"
_WHERE = r"(?: (?:on|in) (?:my |this |the )?(?:computer|pc|laptop|files|system|drive))?"
FIND = [rf"(?:find|search for|look for|locate|where(?:'s| is| are)) (?:my |the |a |an )?{_KIND} (?:called |named )?(?P<q>.+?){_WHERE}",
        rf"(?:find|search for|look for|locate|where(?:'s| is| are)) (?:my |the |a |an )?(?P<q>.+?) {_KIND}{_WHERE}"]
_AND_OPEN = rf"{_WHERE} and (?:open|play|show|watch) (?:it|them)"
OPEN = [rf"(?:open|play|watch|show me|find and open) (?:my |the |a |an )?{_KIND} (?:called |named )?(?P<q>.+?){_WHERE}",
        rf"(?:find|search for|look for) (?:my |the |a |an )?{_KIND} (?:called |named )?(?P<q>.+?){_AND_OPEN}",
        rf"(?:find|search for|look for) (?:my |the |a |an )?(?P<q>.+?) {_KIND}{_AND_OPEN}"]
ALOUD = r"(?: out loud| aloud| to me| for me)"

NUMBERS = {w: i for i, w in enumerate("one two three four five six seven eight nine ten".split(), 1)}
NUMBERS.update(once=1, twice=2)
COUNT = r"(?: (once|twice|(?:\d{1,2}|" + "|".join(list(NUMBERS)[:10]) + r") times?))?"
DOMAIN = re.compile(r"(?:https?://)?(?:[a-z0-9-]+\.)+(?:com|org|net|io|dev|ai|co|in|uk|us|edu|gov|app|tv|me|info)"
                    r"(?:/[^\s]*)?", re.I)
SITES = {"youtube": "youtube.com", "google": "google.com", "gmail": "mail.google.com",
         "github": "github.com", "wikipedia": "wikipedia.org", "google maps": "google.com/maps"}
SPOKEN_KEYS = {"control": "ctrl", "windows": "win", "command": "cmd", "option": "alt", "page down": "page_down", "page up": "page_up",
               "caps lock": "caps_lock", "space bar": "space", "spacebar": "space", "back space": "backspace",
               "down arrow": "down", "up arrow": "up", "left arrow": "left", "right arrow": "right"}

# phrase -> shortcut, as on Windows; system.SHORTCUTS translates them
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
# phrase -> (note, action) for the computer itself, whatever app is in front
MEDIA = {
    "(?:turn )?(?:the )?volume up|turn (?:the volume|it) up|louder": ("Volume up", "volume_up"),
    "(?:turn )?(?:the )?volume down|turn (?:the volume|it) down|quieter": ("Volume down", "volume_down"),
    "mute|mute (?:the )?(?:sound|volume|pc|computer)": ("Muted", "mute"),
    "unmute|unmute (?:the )?(?:sound|volume|pc|computer)": ("Sound on", "unmute"),
    "(?:play|pause|resume)(?: (?:the |this )?(?:music|song|video))?": ("Pressed play / pause", "play_pause"),
    "(?:next|skip)(?: (?:the |this )?(?:song|track))": ("Next track", "next"),
    "previous (?:song|track)": ("Previous track", "previous"),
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


def parse_devices(low):
    """(what to do, with which device) for requests about connected devices, or None."""
    here = r"(?: (?:connected|plugged in|attached))?(?: (?:to|on) (?:my |this |the )?(?:computer|pc|laptop|mac|network))?"
    if re.fullmatch(rf"what(?:'s| is| are)(?: connected| plugged in| attached)(?: to (?:my |this |the )?(?:computer|pc|laptop|mac))?"
                    rf"|what devices are{here}|(?:list|show)(?: me)? (?:my |the |all )?(?:connected )?devices{here}", low):
        return "list", ""
    if re.fullmatch(rf"(?:check|scan) (?:my |the |all )?(?:connected )?(?:devices|usb (?:drive|stick)s?){here}"
                    r"(?: for (?:threats|viruses|malware|problems))?", low):
        return "check", ""
    if re.fullmatch(r"forget (?:all )?(?:my |the )?devices", low):
        return "forget", ""
    if found := re.fullmatch(r"(stop watching|watch) (?:my |the |this )?(?:home )?network", low):
        return "network", found[1]
    if found := re.fullmatch(r"(?:allow|trust) (?:the |my )?(?:device )?(.+)", low):
        return "allow", found[1]
    if found := re.fullmatch(r"(?:block|stop using|don't use) (?:the |my )?device (.+)", low):
        return "block", found[1]
    return None


def about_devices(action, words, desktop, ui):
    watch = ui.devices
    if not watch:
        return 'I\'m not checking devices. Say "settings" and turn on New devices, under More'
    if action == "network":
        router = watch.router
        if not router:
            return "I can't see a home network here"
        yes = words == "watch" and ui.approve(*devices.card(router))
        watch.answer(router, yes)
        return "I'll tell you when something new joins it" if yes else "Okay, I'm not watching this network"
    if action == "forget":
        if not ui.approve("Forget all devices, your answers about them and what I learned?"):
            return "Okay, I kept them"
        watch.forget()
        return "Forgotten. What is connected now counts as yours"
    if action in ("allow", "block"):
        try:
            device = watch.find(words)
        except ValueError as e:
            raise NotMine(str(e)) from None
        if action == "allow":
            device["trouble"] = devices.judge(device)
            if not ui.approve(*devices.card(device)):
                return "Okay, nothing changed"
        watch.answer(device, action == "allow")
        return f"I {'can use' if action == 'allow' else 'will not use'} {devices.title(device)}" + (" now" if action == "allow" else "")
    found = watch.all()
    if not found:
        return "I don't see anything connected yet"
    if action == "list":
        groups = {}
        for device in found:
            groups.setdefault(device["how"], []).append(devices.title(device))
        return ". ".join(f"{how[0].upper() + how[1:]}: {', '.join(names[:12])}" + (f" and {len(names) - 12} more" if len(names) > 12 else "")
                         for how, names in groups.items())
    notes = []
    for device in found:
        desktop.check()
        if device["how"] == "network":
            ui.status(f"Checking {devices.title(device)}")
            watch.identify(device)
        else:
            device["trouble"] = devices.judge(device)
        trouble = [text for level, text in device["trouble"] if level == 2 or "keyboard" not in device["does"]]
        for folder in device.get("folders", []):
            ui.status(f"Scanning {folder}")
            clean = system.scan(folder, desktop.check)
            if clean is False:
                trouble.insert(0, "Your virus scanner found something on it. Don't open anything on it")
        if trouble:
            notes.append(f"{devices.title(device)}: {trouble[0]}")
    count = f"I checked {len(found)} device{'s' * (len(found) != 1)}"
    return f"{count}. " + (". ".join(notes[:6]) if notes else "No signs of trouble, though that is not a guarantee")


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

    if found := routines.parse(low, said):
        return Command("routine_run" if found[0] == "run" else "routine", found)
    if found := notes.parse(low, said):
        return Command("note", found, quick=found[0] in ("read", "add"))
    if (query := music.parse(low)) is not None:
        return Command("music", query)
    if thing := pictures.parse(low):
        return Command("pictures", thing, True)
    # "Find a video about cooking" is for the web; "find my holiday video" and "the matrix movie" for this PC.
    web = re.match(r"(?:find|search for|look for|show|get|play|watch)(?: me)? (?:a|an|some|any) |.* about ", low)
    for patterns, action in ((OPEN, "open"), (FIND, "find")):
        for pattern in patterns:
            found = fits(pattern)
            # A plain name only: "the file I saved yesterday in Word" needs Claude.
            if found and web and KIND_WORDS.get(found["k"], found["k"]) in ("video", "song", "photo"):
                return None
            if found and len(found["q"].split()) <= 5 and not re.search(
                    r"\b(?:i|that|which|with|in|and|then|to|for|yesterday|today|last|recent|latest|newest)\b", found["q"]) \
                    and not set(found["q"].split()) <= {"my", "the", "all", "folder", "folders", *KINDS, *KIND_WORDS}:
                kind = KIND_WORDS.get(found["k"], found["k"])
                return Command("find", (action, kind, found["q"]), action == "find")
    if found := fits(rf"read (?:me )?(?:the |my )?(?:file|document) (?:called |named )?(.+?){ALOUD}?"):
        return Command("read_file", found[1])
    if found := fits(rf"read (?:out )?(?:my |the |this )?(screen|window|page|it|this){ALOUD}"
                     rf"|read (?:out )?(?:my |the |this )?(screen|window|page|it|this) out"):
        return Command("aloud_" + ("screen" if (found[1] or found[2]) == "screen" else "window"), None, True)
    if fits(r"(?:(?:come and |let's )?watch|start watching) (?:this |it |the (?:movie|film|show|video) |this (?:movie|film|show|video) )?"
            r"with me|start watching"):
        return Command("watch", True, True)
    if fits(r"(?:you can )?stop watching(?: (?:with me|this|it|the (?:movie|film|show|video)))?|stop watching with me"):
        return Command("watch", False, True)
    if fits(r"(?:flip|toss) a coin|heads or tails"):
        return Command("chance", "coin", True)
    if found := fits(r"roll (?:a |the |one |(\d|two|three) )?(?:die|dice)"):
        return Command("chance", ("dice", {"two": 2, "three": 3}.get(found[1]) or int(found[1] or 1)), True)
    if found := fits(r"(?:pick|choose|give me) a (?:random )?number (?:between|from) (\d{1,9}) (?:and|to) (\d{1,9})"):
        return Command("chance", ("number", int(found[1]), int(found[2])), True)
    if fits(r"(?:how much |what(?:'s| is) (?:my |the )?)?battery(?: level| left| life)?(?: is left| do i have(?: left)?)?"
            r"|how(?:'s| is) (?:my |the )?battery|is (?:my |the )?(?:laptop|pc|computer) charging"):
        return Command("battery", None, True)
    if found := parse_devices(low):
        return Command("devices", found, found[0] in ("list", "check"))
    if fits(r"help|what can you do|what can i say"):
        return Command("help", quick=True)
    # "Open settings" means those of the computer.
    if fits(r"settings|preferences|(?:(?:open|show|change) )?(?:me )?(?:your|ghost(?:'?s)?) (?:settings|preferences)"
            r"|(?:add|set|enter|change|save) (?:my |the |an |your )?(?:claude )?api key"):
        return Command("settings", quick=True)
    if fits(r"what time is it|what(?:'s| is) the time|(?:tell me )?the time"):
        return Command("time", quick=True)
    if fits(r"what(?:'s| is) (?:the date|today'?s date|the date today)|what day is it(?: today)?"):
        return Command("date", quick=True)
    if found := timers.parse(low):
        return Command("timer", found, quick=True)
    if (result := quick_math.answer(low)) is not None:
        return Command("math", result, quick=True)
    if fits(r"(?:clear|erase|remove) (?:the |my |all |all the )?(?:screen|drawings?|ink)"):
        return Command("clear", quick=True)
    if fits(r"be quiet|quiet|stop talking|don't talk|voice off"):
        return Command("talk", False, quick=True)
    if fits(r"talk to me|speak to me|start talking|voice on"):
        return Command("talk", True, quick=True)
    if found := (fits(r"point (?:at|to|out) (?:the |my )?(.+?)(?: button| link| menu| tab| icon)?(?: on (?:my|the) screen)?")
                 or fits(r"where(?:'s| is) (?:the )?(.+?)(?: button| link| menu| tab| icon|(?: on (?:my|the) screen))+")):
        return Command("point", found[1], quick=True)
    if fits(r"(?:take |make )?(?:a )?screenshot"):
        return Command("screenshot", quick=True)
    if found := fits(r"(read|copy) (?:all )?(?:the |my )?(?:text (?:on|from|in) )?(?:the |my |this )?(screen|window)"):
        return Command("read_" + found[2] if found[1] == "read" else "copy_" + found[2], quick=found[1] == "read")
    if found := fits(r"scroll (up|down|left|right)(?: (a little|a bit|a lot))?" + COUNT):
        amount = {"a little": 2, "a bit": 2, "a lot": 15}.get(found[2], 6) * count_of(found[3])
        return Command("scroll", (found[1], amount), True)
    for phrase, action in MEDIA.items():
        if fits(phrase):
            return Command("media", action, True)
    for phrase, keys in SHORTCUTS.items():
        if fits(phrase):
            return Command("shortcut", keys)
    if fits(r"(?:show|go to) (?:the |my )?desktop"):
        return Command("desktop")
    if fits(r"switch (?:windows?|apps?)"):
        return Command("switch")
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
def front_window():
    """The window the user is working in. Never the desktop, the taskbar or Ghost."""
    window = system.foreground()
    if not window or system.window_pid(window) == os.getpid() or system.is_desktop(window):
        raise ValueError("No window is in front. Click the one you mean, then ask again")
    return window


def window_area(window, desktop):
    """The part of a window that is on this monitor: (left, top, right, bottom)."""
    x0, y0, x1, y1 = system.window_rect(window)
    box = (max(x0, desktop.left), max(y0, desktop.top),
           min(x1, desktop.left + desktop.mw), min(y1, desktop.top + desktop.mh))
    if box[2] - box[0] < 8 or box[3] - box[1] < 8:
        raise ValueError("I can't see that window on this screen")
    return box


def open_app(target):
    name = system.APPS.get(target.lower(), target)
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


def point_at(words, desktop, ui):
    """Point at these words on the screen, or leave it to Claude if they are not there exactly once."""
    image = control.grab((desktop.left, desktop.top, desktop.left + desktop.mw, desktop.top + desktop.mh))
    lines = reader.read(image)
    desktop.check()
    plain = lambda text: " ".join(re.findall(r"\w+", text.lower()))
    wanted = plain(words)
    hits = [n for n in lines if wanted and plain(n.text) == wanted]
    if len(hits) != 1:
        hits = [n for n in lines if wanted and re.search(rf"\b{re.escape(wanted)}\b", plain(n.text)) and len(n.text) < 60]
    if len(hits) != 1:
        raise NotMine(f"I can't tell which {words!r} you mean")
    ui.point(desktop.left + hits[0].x * desktop.mw / image.width, desktop.top + hits[0].y * desktop.mh / image.height,
             hits[0].text[:40], False)
    return "Here it is"


def words_of(query):
    """What to look for in file names: "the matrix" -> "matrix", but "the end" stays."""
    words = [w for w in re.split(r"[\s._-]+", query.lower()) if w]
    useful = [w for w in words if w not in ("the", "a", "an", "of", "my", "from", "called", "named", "about")]
    return " ".join(useful or words)


def locate(kind, query, desktop):
    found, complete = files.find_paths(words_of(query), "", desktop.check, 10, KINDS[kind])
    if kind == "folder":
        found = [p for p in found if os.path.isdir(p)]
    elif KINDS[kind]:  # a folder can be called "Summer.mp4"
        found = [p for p in found if os.path.isfile(p)]
    return found, complete


def find(action, kind, query, desktop, ui):
    """Find files by name on this computer, and open the newest with "open"."""
    found, complete = locate(kind, query, desktop)
    what = "file" if kind == "file" else kind
    if not found:
        if kind in ("video", "song", "photo"):
            raise NotMine(f"There's no {what} called {query} on this computer")  # Claude can look online
        return f"I couldn't find a {what} called {query}" + ("" if complete else ". I didn't have time to look everywhere")

    def ask(question, detail=""):
        if not ui.approve(question, detail):
            raise PermissionError("Okay, I left it alone")
    if action == "open":
        note = files.open_file(found[0], ask)
        return note + (f". There are {len(found) - 1} more like it" if len(found) > 1 else "")
    shown = "; ".join(files.short(p) for p in found[:5])
    more = f" and {len(found) - 5} more" if len(found) > 5 else ""
    return f"Found {len(found)}: {shown}{more}. Say \"open the {what} {query}\" to open the newest"


def read_file(query, desktop, ui):
    """Read a text file out loud."""
    found, _ = locate("document", query, desktop)
    if not found:
        raise NotMine(f"There's no document called {query} on this computer")

    def ask(question, detail=""):
        if not ui.approve("Read this private file out loud?", detail):
            raise PermissionError("Okay, I left it alone")
    try:
        text = files.read(found[0], 0, ask).split("\n\n[There is more.")[0]
    except ValueError as e:
        raise NotMine(str(e)) from None  # a PDF or Word file: Claude can open it and look
    ui.read_aloud(text)
    return f"Reading {files.short(found[0])} out loud. Say \"stop\" to end it"


def routine(kind, what):
    """Make, forget or list routines. Returns the note for the user."""
    saved = routines.load()
    if kind == "list":
        if not saved:
            return 'You have no routines yet. Try "when I say good morning, open Gmail, then tell me the time"'
        return "Your routines: " + "; ".join(f'"{name}": {", then ".join(steps)}' for name, steps in saved.items())
    if kind == "forget":
        del saved[what]
        routines.save(saved)
        return f'Forgot "{what}"'
    name, parts = what
    steps = []
    for part in parts:  # "type Best, Sam" was cut at its comma
        if steps and steps[-1].lower().startswith("type ") and not parse(part):
            steps[-1] += ", " + part
        else:
            steps.append(part)
    clash = parse(name)
    if clash and clash.name != "routine_run":
        return f'"{name}" already means something to me. Pick another phrase'
    if not steps or len(steps) > routines.STEPS:
        return f"A routine can have 1 to {routines.STEPS} steps"
    for step in steps:
        command = parse(step)
        if not command or command.name.startswith("routine"):
            return f'I can\'t do "{step}" by myself, so it can\'t be in a routine. Say "help" for what I can do'
    if name not in saved and len(saved) >= routines.MOST:
        return f"You already have {routines.MOST} routines. Forget one first"
    saved[name] = steps
    routines.save(saved)
    return f'Now when you say "{name}" I\'ll ' + ", then ".join(steps)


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
    if name == "devices":
        return about_devices(*arg, desktop, ui)
    if name == "note":
        return notes.run(*arg, ui.approve)
    if name == "watch":
        return ui.watch(arg)
    if name == "music":
        note = music.run(arg, KINDS["song"], desktop.check)
        if note is None:
            raise NotMine(f"There's no music like {arg} on this computer" if arg else "There's no music on this computer")
        return note
    if name == "pictures":
        return ui.show_pictures(arg)
    if name == "find":
        return find(*arg, desktop, ui)
    if name == "read_file":
        return read_file(arg, desktop, ui)
    if name == "chance":
        if arg == "coin":
            return random.choice(["Heads", "Tails"])
        if arg[0] == "dice":
            rolls = [random.randint(1, 6) for _ in range(arg[1])]
            return f"You rolled {rolls[0]}" if len(rolls) == 1 else f"You rolled {', '.join(map(str, rolls))}: {sum(rolls)}"
        low_end, high_end = sorted(arg[1:])
        return str(random.randint(low_end, high_end))
    if name == "battery":
        battery = psutil.sensors_battery()
        if battery is None:
            return "This computer has no battery"
        state = "charging" if battery.power_plugged else "on battery"
        left = "" if battery.power_plugged or battery.secsleft < 0 else ", about " + timers.spoken(battery.secsleft) + " left"
        return f"Battery at {round(battery.percent)}%, {state}{left}"
    if name == "routine":
        return routine(*arg)
    if name == "routine_run":
        done = []
        for step in routines.steps(arg[1]):
            command = parse(step)
            if not command or command.name.startswith("routine"):
                done.append(f'I skipped "{step}"')
                continue
            try:
                done.append(run(command, desktop, ui))
            except NotMine as e:
                # A routine only runs built-ins, so never hand the rest to Claude:
                # the steps already done would be repeated.
                done.append(f'I stopped at "{step}": {e}' if str(e) else f'I stopped at "{step}"')
                break
            desktop.sleep(0.8)  # let an app that was just opened come up
        return ". ".join(done) or "That routine is empty"
    if name == "timer":
        kind, what = arg
        return timers.add(*what) if kind == "add" else timers.left() if kind == "list" else timers.cancel()
    if name == "time":
        return "It's " + time.strftime("%I:%M %p").lstrip("0")
    if name == "date":
        return "It's " + time.strftime("%A, %d %B %Y").replace(" 0", " ")
    if name == "math":
        return arg
    if name == "clear":
        ui.clear()
        return "Cleared"
    if name == "talk":
        ui.talk(arg)
        return "I'll answer out loud" if arg else "Okay, I'll stay quiet"
    if name == "point":
        return point_at(arg, desktop, ui)
    if name == "open":
        return open_app(arg)
    if name == "visit":
        control.open_target(arg)
        return "Opened " + arg.split("//")[1].split("/")[0]
    if name == "type":
        front_window()
        act("type", {"text": arg})
        return "Typed"
    if name in ("key", "shortcut"):
        front_window()
        if name == "shortcut":
            arg = system.SHORTCUTS.get(arg, arg), 1
        act("key", {"text": arg[0], "repeat": arg[1]})
        return "Pressed " + arg[0].replace("_", " ") + (f" {arg[1]} times" if arg[1] > 1 else "")
    if name == "media":
        system.media(arg[1])
        return arg[0]
    if name == "desktop":
        system.show_desktop()
        return "Here's your desktop"
    if name == "switch":
        desktop.perform("key", {"text": system.SWITCH})
        return "Switched"
    if name == "scroll":
        direction, amount = arg
        window = front_window()
        # The wheel goes to whatever is under the mouse, so it has to be over the right window.
        if system.window_at(*system.cursor()) != window:
            x0, y0, x1, y1 = window_area(window, desktop)
            system.set_cursor((x0 + x1) // 2, (y0 + y1) // 2)
            desktop.sleep(0.05)
        desktop.perform("scroll", {"scroll_direction": direction, "scroll_amount": amount})
        return "Scrolled " + direction
    if name == "window":
        window = front_window()
        if arg == "close":
            gate = desktop.needs_approval("key", {"text": "alt+f4"})
            if gate and not ui.approve(gate[1]):
                raise PermissionError("Okay, I left it alone")
            system.window_action(window, "close")  # the app can still ask to save
            return "Asked the window to close"
        system.window_action(window, arg)
        return arg.capitalize() + "d"
    screen = (desktop.left, desktop.top, desktop.left + desktop.mw, desktop.top + desktop.mh)
    if name == "screenshot":
        folder = os.path.join(system.pictures_folder(), "Screenshots")
        os.makedirs(folder, exist_ok=True)
        path = os.path.join(folder, time.strftime("Ghost %Y-%m-%d %H.%M.%S.png"))
        control.grab(screen).save(path)
        return "Saved to Pictures, Screenshots: " + os.path.basename(path)
    if name in ("read_screen", "read_window", "copy_screen", "copy_window", "aloud_screen", "aloud_window"):
        action, what = name.split("_")
        area = screen if what == "screen" else window_area(front_window(), desktop)
        text = "\n".join(line.text for line in reader.read(control.grab(area)))
        desktop.check()
        if not text:
            return "I couldn't find any text there"
        if action == "aloud":
            ui.read_aloud(text)
            words = len(text.split())
            return f'Reading {words} word{"s" * (words != 1)} out loud. Say "stop" to end it'
        if action == "copy":
            ui.copy(text)
            words = len(text.split())
            return f"Copied {words} word{'s' * (words != 1)} from the {what}"
        flat = " ".join(text.split())
        return flat if len(flat) <= 500 else flat[:500] + f'\u2026 Say "copy my {what}" for all of it.'
    raise ValueError(f"Unknown command: {name}")
