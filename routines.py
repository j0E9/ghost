"""
routines.py - the user's own phrases for several built-in commands in a row:
"when I say good morning, open Gmail, then tell me the time and then read my to do list".

Every step has to be a built-in command (see commands.py), so a routine runs without Claude and
each step keeps its own safety checks. Routines are saved in routines.json in Ghost's settings folder.
"""

import json
import os
import re
import tempfile

import notes
import system

file = None  # tests point this somewhere else
MOST = 30
STEPS = 8
_SPLIT = re.compile(r",? (?:and then|then|after that|and after that) |, ")


def where():
    return file or os.path.join(system.settings_folder(), "routines.json")


def load():
    try:
        with open(where(), encoding="utf-8") as f:
            found = json.load(f)
        return {k: v for k, v in found.items() if isinstance(k, str) and isinstance(v, list)}
    except (FileNotFoundError, ValueError, AttributeError):
        return {}


def save(routines):
    target = where()
    os.makedirs(os.path.dirname(target), exist_ok=True)
    handle, temporary = tempfile.mkstemp(dir=os.path.dirname(target), suffix=".tmp")
    with os.fdopen(handle, "w", encoding="utf-8") as f:
        json.dump(routines, f, indent=2)
    os.replace(temporary, target)


def clean(name):
    return " ".join(re.sub(r"[^\w' ]", " ", name.lower()).split())


def parse(low, said):
    """-> ("make", (name, steps)), ("forget", name), ("list", None), ("run", name) or None."""
    raw = said.lower()
    if len(raw) == len(said) and (found := re.fullmatch(
            r"when i say [\"'\u201c]?(?P<name>[^,\"'\u201d]+?)[\"'\u201d]?, (?:you should |please )?(?:do this:? |do |then )?"
            r"(?P<steps>.+)", raw)):
        steps = said[found.start("steps"):]
        return "make", (clean(found["name"]), [s.strip() for s in _SPLIT.split(steps) if s.strip()])
    if found := re.fullmatch(r"when i say [\"'\u201c]?(?P<name>.+?)[\"'\u201d]?,? (?:you should |please )?"
                             r"(?:do this:? |do |then )?(?P<steps>(?:open|go to|launch|start|tell|say|read|scroll|press"
                             r"|search|google|type|set|remind|turn|mute|unmute|play|pause|what|show|minimi|maximi|take|"
                             r"volume|calculate|convert|copy|paste|save|clear|add).+)", low):
        steps = notes.original(said, low, *found.span("steps"))
        return "make", (clean(found["name"]), [s.strip() for s in _SPLIT.split(steps) if s.strip()])
    if found := re.fullmatch(r"(?:forget|delete|remove) (?:the |my )?(?:routine )?[\"'\u201c]?(.+?)[\"'\u201d]?"
                             r"(?: routine)?", low):
        if clean(found[1]) in load():
            return "forget", clean(found[1])
    if re.fullmatch(r"(?:list|show|what are) (?:my |the )?routines|what routines do i have", low):
        return "list", None
    if clean(low) in load():
        return "run", clean(low)
    return None


def steps(name):
    return load().get(name, [])
