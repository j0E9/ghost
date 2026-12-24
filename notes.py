"""
notes.py - notes and lists that need no AI and no internet: "take a note that the plumber comes at 3",
"add milk to my shopping list", "what's on my shopping list?".

Each list is a plain text file in Documents, Ghost, one item per line, so the user can open and
change it with any editor.
"""

import os
import re
import time

import system

folder = None  # tests point this somewhere else
MOST = 25  # items read out at once
_LIST = r"(?:my |the |a )?(?!(?:the|my|a|this|that) list)(?P<list>(?:(?!and |then |with |to |in )[a-z'-]+ ){0,2}?(?!and |then |with |to |in )[a-z'-]+) list"
_NOTES = r"(?:my |the )?notes"


def where():
    return folder or os.path.join(system.user_folders()["Documents"], "Ghost")


def path(name):
    return os.path.join(where(), ("Notes" if name == "notes" else name.strip().capitalize() + " list") + ".txt")


def items(name):
    try:
        with open(path(name), encoding="utf-8") as f:
            return [line.rstrip("\n") for line in f if line.strip()]
    except FileNotFoundError:
        return []


def _write(name, lines):
    os.makedirs(where(), exist_ok=True)
    with open(path(name), "w", encoding="utf-8") as f:
        f.writelines(line + "\n" for line in lines)


def original(said, low, start, end):
    """low[start:end] as the user wrote it. low is said in lowercase, without the commas after words."""
    if len(said.lower()) != len(said):
        return low[start:end]
    kept = [i for i, ch in enumerate(said)
            if not (ch == "," and i and (said[i - 1].isalnum() or said[i - 1] == "_") and said[i + 1:i + 2] == " ")]
    if len(kept) != len(low) or start >= end:
        return low[start:end]
    return said[kept[start]:kept[end - 1] + 1]


def parse(low, said):
    """-> (action, list name, text) or None. `said` keeps the user's capitals for what is saved."""
    def text_of(found):
        return original(said, low, *found.span("text")).strip()

    if found := (re.fullmatch(r"(?:take|make|write) (?:a )?note(?: that| of| saying)?:? (?P<text>.+)", low)
                 or re.fullmatch(r"note (?:that|down) (?P<text>.+)", low)):
        return "add", "notes", text_of(found)
    if found := re.fullmatch(rf"(?:add|put) (?P<text>.+?) (?:to|on) {_LIST}", low):
        return "add", found["list"], text_of(found)
    if found := re.fullmatch(rf"(?:remove|delete|take|cross) (?P<text>.+?) (?:off|from) {_LIST}", low):
        return "remove", found["list"], found["text"]
    if found := re.fullmatch(rf"(?:what(?:'s| is) on|read(?: me)?|show(?: me)?|open) {_LIST}"
                             rf"|(?:read(?: me)?|show(?: me)?|open|what are) {_NOTES}", low):
        return ("open" if low.startswith("open") else "read"), found["list"] or "notes", ""
    if found := re.fullmatch(rf"(?:clear|empty|delete|erase) {_LIST}|(?:clear|delete|erase) (?:all )?{_NOTES}", low):
        return "clear", found["list"] or "notes", ""
    return None


def run(action, name, text, approve):
    """Carry it out. Returns the note for the user."""
    title = "your notes" if name == "notes" else f"your {name} list"
    lines = items(name)
    if action == "add":
        entry = time.strftime("%d %b %H:%M  ") + text if name == "notes" else text
        _write(name, lines + [entry])
        return f"Added to {title}" if name == "notes" else f"Added {text} to {title}"
    if action == "read":
        if not lines:
            return f"There's nothing in {title}"
        shown = [re.sub(r"^\d\d \w{3} \d\d:\d\d  ", "", line) for line in lines[-MOST:]]  # the date stays in the file
        more = f" and {len(lines) - MOST} older ones" if len(lines) > MOST else ""
        return f"In {title}: " + "; ".join(shown) + more
    if action == "open":
        if not lines:
            return f"There's nothing in {title}"
        system.open_path(path(name))
        return f"Opened {title}"
    if action == "remove":
        keep = [line for line in lines if line.lower() != text and not line.lower().endswith("  " + text)]
        if len(keep) == len(lines):
            return f"I couldn't find {text} in {title}"
        _write(name, keep)
        return f"Removed {text} from {title}"
    if action == "clear":
        if not lines:
            return f"There's nothing in {title}"
        if not approve(f"Clear {title}? {len(lines)} item{'s' * (len(lines) != 1)} will be gone"):
            raise PermissionError("Okay, I left it alone")
        _write(name, [])
        return f"Cleared {title}"
    raise ValueError(action)
