"""
timers.py - timers and reminders that need no AI and no internet: "set a timer for 4 minutes",
"remind me in 10 minutes to take the tea out".

They live in memory only, so they end when Ghost is closed. on_ring(note) is called from a
timer thread when one goes off; Ghost sets it to show and say the note.
"""

import re
import threading
import time

MOST = 24 * 60 * 60  # a day
WORDS = {w: i for i, w in enumerate(
    "one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen "
    "sixteen seventeen eighteen nineteen twenty".split(), 1)}
WORDS.update(a=1, an=1, thirty=30, forty=40, fifty=50, sixty=60, ninety=90)
UNIT = {"s": 1, "m": 60, "h": 3600}
_AMOUNT = r"(?:\d{1,4}(?:\.\d{1,2})?|" + "|".join(sorted(WORDS, key=len, reverse=True)) + ")"
_UNITS = r"(?:seconds?|secs?|minutes?|mins?|hours?|hrs?)"
_PART = rf"{_AMOUNT}(?: and a half)?[ -]{_UNITS}"
DURATION = rf"(?:half an hour|{_PART}(?:(?:,? and | ){_PART})*(?: and a half)?)"

on_ring = print
_lock = threading.Lock()
_timers = []  # (when it goes off, label, threading.Timer)


def seconds_in(text):
    """'1 hour and 30 minutes' -> 5400, or None."""
    if not re.fullmatch(DURATION, text):
        return None
    if text == "half an hour":
        return 1800
    total, unit = 0, 0
    for amount, half, name in re.findall(rf"\b({_AMOUNT})( and a half)?[ -]({_UNITS})\b", text):
        unit = UNIT[name[0]]
        total += ((float(amount) if amount[0].isdigit() else WORDS[amount]) + 0.5 * bool(half)) * unit
    if text.endswith(" and a half"):
        total += unit / 2
    return round(total)


def parse(low):
    """A lowercase request -> ("add", (seconds, label)), ("list", None), ("cancel", None) or None."""
    if re.fullmatch(r"(?:cancel|delete|remove|clear|turn off|stop) (?:the |my |all |all the |all my )?"
                    r"(?:timers?|reminders?|alarms?)", low):
        return "cancel", None
    if re.fullmatch(r"(?:how (?:long|much time) is left|how long left|what(?:'s| is) left)(?: on (?:the |my )?timers?)?"
                    r"|(?:what|which|list|show)(?: are)? (?:my |the )?(?:timers|reminders)(?: do i have)?", low):
        return "list", None
    when, what = rf"(?P<when>{DURATION})", r"(?P<what>.+?)"
    found = (re.fullmatch(rf"(?:set |start )?(?:a |an )?(?:timer|alarm) (?:for |of )?{when}", low)
             or re.fullmatch(rf"(?:set |start )(?:a |an )?{when} (?:timer|alarm)", low)
             or re.fullmatch(rf"(?:set |start )?(?:a |an )?{when} (?:timer|alarm) (?:for|to) {what}", low)
             or re.fullmatch(rf"(?:set |start )?(?:a |an )?(?:timer|alarm) (?:for |of )?{when} (?:for|to) {what}", low)
             or re.fullmatch(rf"remind me in {when}", low)
             or re.fullmatch(rf"remind me in {when} (?:to |about |that )?{what}", low)
             or re.fullmatch(rf"remind me (?:to |about |that )?{what} in {when}", low))
    if not found:
        return None
    seconds = seconds_in(found["when"])
    if not seconds or seconds > MOST:
        return None
    return "add", (seconds, found.groupdict().get("what") or "")


def spoken(seconds):
    """5400 -> '1 hour 30 minutes'."""
    seconds = max(1, round(seconds))
    out = []
    for name, size in (("hour", 3600), ("minute", 60), ("second", 1)):
        n, seconds = divmod(seconds, size)
        if n:
            out.append(f"{n} {name}{'s' * (n != 1)}")
    return " ".join(out[:2])


def add(seconds, label=""):
    """Start a timer. Returns the note for the user."""
    def ring():
        with _lock:
            _timers[:] = [t for t in _timers if t[2] is not timer]
        on_ring(f"Reminder: {label[0].upper() + label[1:]}" if label else "Time's up!")

    timer = threading.Timer(seconds, ring)
    timer.daemon = True
    with _lock:
        _timers.append((time.monotonic() + seconds, label, timer))
    timer.start()
    return f"I'll remind you in {spoken(seconds)}" + (f" to {label}" if label else "")


def left():
    with _lock:
        now = time.monotonic()
        rows = [f"{spoken(when - now)} left" + (f" ({label})" if label else "")
                for when, label, _ in sorted(_timers, key=lambda t: t[0])]
    return "; ".join(rows) if rows else "No timers are running"


def cancel():
    with _lock:
        count = len(_timers)
        for _, _, timer in _timers:
            timer.cancel()
        _timers.clear()
    return f"Cancelled {count} timer{'s' * (count != 1)}" if count else "No timers are running"
