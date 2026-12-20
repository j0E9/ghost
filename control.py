"""
control.py - Ghost's hands and eyes: screenshots, mouse, keyboard, opening apps.

The same on every computer; the `system` package does the platform's part. Every action
checks the stop event first, so the stop key halts Ghost in the middle of a click
sequence or a sentence.
"""

import base64
import difflib
import io
import math
import time
import webbrowser

import reader
import system


class Stopped(Exception):
    """The user pressed the stop key."""


# ---- Keys ----------------------------------------------------------------
MODIFIERS = {"ctrl": "ctrl", "control": "ctrl", "control_l": "ctrl", "shift": "shift", "shift_l": "shift",
             "alt": "alt", "alt_l": "alt", "option": "alt", "super": "super", "super_l": "super",
             "win": "super", "cmd": "super", "command": "super", "meta": "super"}
KEYS = {"return": "enter", "enter": "enter", "kp_enter": "enter", "tab": "tab", "escape": "esc", "esc": "esc",
        "backspace": "backspace", "space": "space", "delete": "delete", "del": "delete", "insert": "insert",
        "home": "home", "end": "end", "page_up": "page_up", "pageup": "page_up", "prior": "page_up",
        "page_down": "page_down", "pagedown": "page_down", "next": "page_down", "left": "left", "up": "up",
        "right": "right", "down": "down", "caps_lock": "caps_lock", "print": "print", "menu": "menu",
        **{f"f{n}": f"f{n}" for n in range(1, 25)}}
CHAR_NAMES = {"minus": "-", "plus": "+", "equal": "=", "comma": ",", "period": ".", "slash": "/",
              "backslash": "\\", "semicolon": ";", "apostrophe": "'", "grave": "`",
              "bracketleft": "[", "bracketright": "]"}
OWN_HOTKEYS = set("azcqxm" + system.PEN_KEY.lower())  # Ctrl+Alt+these belong to Ghost


def parse_keys(combo):
    """'ctrl+shift+t' -> ['ctrl', 'shift', 't']"""
    combo = combo.strip()
    parts = combo[:-2].split("+") + ["+"] if combo.endswith("++") else combo.split("+")
    if combo == "+":
        parts = ["+"]
    keys = []
    for part in parts:
        name = part.strip().lower()
        if name in MODIFIERS:
            keys.append(MODIFIERS[name])
        elif name in KEYS:
            keys.append(KEYS[name])
        else:
            char = CHAR_NAMES.get(name, name)
            shift = system.needs_shift(char) if len(char) == 1 else None
            if shift is None:
                raise ValueError(f"Unknown key: {part!r}")
            if shift:
                keys.append("shift")
            keys.append(char)
    keys = list(dict.fromkeys(keys))
    if "ctrl" in keys and "alt" in keys and OWN_HOTKEYS & set(keys):
        raise ValueError("That shortcut is reserved for controlling Ghost itself")
    return keys


# ---- Screen --------------------------------------------------------------
def resized_size(width, height, max_edge=1960, max_tokens=4784):
    """Largest size the API accepts as is. 1960 px keeps screenshots under the
    stricter limit that applies once a request holds more than 20 images."""
    def fits(w, h):
        return (math.ceil(w / 28) * 28 <= max_edge and math.ceil(h / 28) * 28 <= max_edge
                and math.ceil(w / 28) * math.ceil(h / 28) <= max_tokens)
    if fits(width, height):
        return width, height
    if height > width:
        h, w = resized_size(height, width, max_edge, max_tokens)
        return w, h
    aspect = width / height
    lo, hi = 1, width
    while lo + 1 < hi:
        mid = (lo + hi) // 2
        if fits(mid, max(round(mid / aspect), 1)):
            lo = mid
        else:
            hi = mid
    return lo, max(round(lo / aspect), 1)


def active_monitor():
    """Index of the monitor showing the window the user is working in."""
    found = system.monitors()
    window = system.foreground()
    if window:
        x0, y0, x1, y1 = system.window_rect(window)
        shared = [max(0, min(x1, x + w) - max(x0, x)) * max(0, min(y1, y + h) - max(y0, y))
                  for _, x, y, w, h in found]
        if any(shared):
            return shared.index(max(shared))
    return next((i for i, (_, x, y, w, h) in enumerate(found) if x <= 0 < x + w and y <= 0 < y + h), 0)


def covered():
    """The area of Ghost's own dock when screenshots would show it, else None. Set by the dock."""


def grab(bbox):
    """A picture of a screen area (left, top, right, bottom), at full resolution."""
    image = system.grab(bbox)
    box = covered()
    if box:  # plain grey instead of the dock, so that Ghost never reads itself
        from PIL import ImageDraw
        left, top, right, bottom = bbox
        sx, sy = image.width / (right - left), image.height / (bottom - top)
        x0, y0 = max(box[0], left) - left, max(box[1], top) - top
        x1, y1 = min(box[2], right) - left, min(box[3], bottom) - top
        if x1 > x0 and y1 > y0:
            ImageDraw.Draw(image).rectangle((x0 * sx, y0 * sy, x1 * sx, y1 * sy), fill="#808080")
    return image


# ---- Opening apps --------------------------------------------------------
_apps = None


def installed_apps():
    """{name: how to start it} of the user's apps."""
    global _apps
    if _apps is None:
        _apps = system.installed_apps()
    return _apps


def find_app(name, apps):
    """The one app `name` means, or ValueError listing close ones."""
    wanted = name.strip().lower()
    lower = {a.lower(): a for a in apps}
    if wanted in lower:
        return lower[wanted]
    hits = [a for a in lower if wanted and wanted in a]
    if len(hits) == 1:
        return lower[hits[0]]
    close = hits or difflib.get_close_matches(wanted, lower, n=6, cutoff=0.5)
    options = ", ".join(lower[c] for c in close[:10]) or "nothing similar"
    raise ValueError(f"No single app matches {name!r}. Closest: {options}")


def open_target(target):
    """Open an installed app by name, or an http(s) address. Nothing else: no
    file paths, no commands, no arguments."""
    if target.lower().startswith(("http://", "https://")):
        webbrowser.open(target)
        return f"Opened {target} in the default browser"
    apps = installed_apps()
    name = find_app(target, apps)
    system.launch(apps[name])
    return f"Opened {name}"


# ---- The desktop ---------------------------------------------------------
class Desktop:
    """One monitor, addressed in the pixels of the screenshots sent to Claude."""

    def __init__(self, stop, monitor=0):
        self.stop = stop
        self.button_held = False
        self.select_monitor(monitor)

    def select_monitor(self, index):
        found = system.monitors()
        if not 0 <= index < len(found):
            raise ValueError(f"There are {len(found)} monitors, numbered from 0")
        self.monitor, self.monitor_count = index, len(found)
        _, self.left, self.top, self.mw, self.mh = found[index]
        self.w, self.h = resized_size(self.mw, self.mh)

    def check(self):
        if self.stop.is_set():
            raise Stopped()

    def sleep(self, seconds):
        if self.stop.wait(max(0, seconds)):
            raise Stopped()

    # -- eyes --
    def _grab(self, bbox, size):
        from PIL import Image
        shot = grab(bbox)
        if shot.size != size:
            shot = shot.resize(size, Image.LANCZOS)
        buf = io.BytesIO()
        shot.save(buf, "JPEG", quality=85)
        return {"type": "image", "source": {
            "type": "base64", "media_type": "image/jpeg",
            "data": base64.standard_b64encode(buf.getvalue()).decode()}}

    def screenshot(self):
        self.check()
        return self._grab((self.left, self.top, self.left + self.mw, self.top + self.mh),
                          (self.w, self.h))

    def zoom(self, region):
        self.check()
        x0, y0, x1, y1 = region
        a, b = self.to_screen((x0, y0)), self.to_screen((min(x1, self.w - 1), min(y1, self.h - 1)))
        if b[0] <= a[0] or b[1] <= a[1]:
            raise ValueError("The zoom region is empty")
        w, h = b[0] - a[0], b[1] - a[1]
        scale = min(self.w / w, self.h / h)
        return self._grab((*a, *b), (max(1, int(w * scale)), max(1, int(h * scale))))

    def read_text(self, region):
        """Exact text on this monitor, or in [x0, y0, x1, y1], one line per row with its centre."""
        self.check()
        x0, y0, x1, y1 = region or (0, 0, self.w, self.h)
        left, top = self.to_screen((x0, y0))
        right, bottom = self.to_screen((min(x1, self.w - 1), min(y1, self.h - 1)))
        if right <= left or bottom <= top:
            raise ValueError("The region is empty")
        rows = []
        image = grab((left, top, right + 1, bottom + 1))
        sx, sy = (right + 1 - left) / image.width, (bottom + 1 - top) / image.height
        for line in reader.read(image):
            x, y = self.from_screen(left + line.x * sx, top + line.y * sy)
            rows.append(f"({x}, {y}) {line.text}")
        self.check()
        return "\n".join(rows) or "No text found there"

    # -- coordinates --
    def to_screen(self, point):
        x, y = point
        if not (0 <= x < self.w and 0 <= y < self.h):
            raise ValueError(f"({x}, {y}) is outside the {self.w}x{self.h} screenshot")
        return (self.left + int((x + 0.5) * self.mw / self.w),
                self.top + int((y + 0.5) * self.mh / self.h))

    def from_screen(self, x, y):
        return (int((x - self.left) * self.w / self.mw), int((y - self.top) * self.h / self.mh))

    # -- safety --
    def needs_approval(self, name, args):
        """(key, question) if the user has to allow this action first, else None."""
        if name in ("key", "hold_key"):
            question = system.risky_shortcut(set(parse_keys(args["text"])))
            if question:
                return None, question
        if name in ("type", "key", "hold_key"):
            windows = [system.foreground()]
        elif name in ("left_click", "right_click", "middle_click", "double_click", "triple_click",
                      "left_click_drag", "left_mouse_down", "left_mouse_up"):
            points = [self.to_screen(args[k]) for k in ("start_coordinate", "coordinate")
                      if args.get(k)] or [system.cursor()]
            windows = [system.window_at(*p) for p in points]
        else:
            return None
        for window in windows:
            exe = system.window_exe(window)
            if exe in system.SENSITIVE:
                return exe, f"Let Ghost use {exe}? Mistakes there can affect your whole computer."
        return None

    def release_all(self):
        if self.button_held:
            self.button_held = False
            system.button("left", False)

    # -- hands --
    def perform(self, name, args):
        """Run one computer-use action. Returns text, or an image block."""
        self.check()
        if name == "screenshot":
            return self.screenshot()
        if name == "zoom":
            return self.zoom(args["region"])
        if name == "cursor_position":
            return "{}, {}".format(*self.from_screen(*system.cursor()))
        if name == "wait":
            self.sleep(min(float(args["duration"]), 300))
        elif name == "mouse_move":
            self._move(args["coordinate"])
        elif name in ("left_click", "right_click", "middle_click", "double_click", "triple_click"):
            count = {"double_click": 2, "triple_click": 3}.get(name, 1)
            button = name.split("_")[0] if count == 1 else "left"
            self._click(args.get("coordinate"), button, count, args.get("text"))
        elif name == "left_click_drag":
            self._drag(args["start_coordinate"], args["coordinate"], args.get("text"))
        elif name == "left_mouse_down":
            self.button_held = True
            system.button("left", True)
        elif name == "left_mouse_up":
            self.button_held = False
            system.button("left", False)
        elif name == "scroll":
            self._scroll(args)
        elif name == "type":
            self._type(args["text"])
        elif name == "key":
            keys = parse_keys(args["text"])
            for _ in range(max(1, min(int(args.get("repeat") or 1), 100))):
                self.check()
                with Held(keys):
                    time.sleep(0.02)
                self.sleep(0.03)
        elif name == "hold_key":
            with Held(parse_keys(args["text"])):
                self.sleep(min(float(args["duration"]), 300))
        else:
            raise ValueError(f"Unknown action: {name}")
        self.sleep(0.12)  # let the app react before the next action
        return "OK"

    def _move(self, point):
        system.set_cursor(*self.to_screen(point))
        self.sleep(0.04)

    def _click(self, point, button, count, modifiers):
        if point:
            self._move(point)
        with Held(parse_keys(modifiers) if modifiers else []):
            with Pinned(*(self.to_screen(point) if point else system.cursor())):
                for n in range(1, count + 1):
                    self.check()
                    system.button(button, True, n)
                    system.button(button, False, n)
                    time.sleep(0.05)

    def _drag(self, start, end, modifiers):
        self._move(start)
        (x0, y0), (x1, y1) = self.to_screen(start), self.to_screen(end)
        with Held(parse_keys(modifiers) if modifiers else []):
            self.button_held = True
            try:
                with Pinned(x0, y0):
                    system.button("left", True)
                    time.sleep(0.03)
                for i in range(1, 21):
                    system.set_cursor(x0 + (x1 - x0) * i // 20, y0 + (y1 - y0) * i // 20)
                    self.sleep(0.015)
                with Pinned(x1, y1):
                    self.release_all()
                    time.sleep(0.03)
            finally:
                self.release_all()

    def _scroll(self, args):
        if args.get("coordinate"):
            self._move(args["coordinate"])
        with Held(parse_keys(args["text"]) if args.get("text") else []):
            for _ in range(max(0, min(int(args["scroll_amount"]), 100))):
                self.check()
                system.wheel(args["scroll_direction"])
                time.sleep(0.02)

    def _type(self, text):
        window = system.foreground()
        text = text.replace("\r\n", "\n").replace("\r", "\n")
        for i, char in enumerate(text):
            self.check()
            if system.foreground() != window:
                raise RuntimeError(f"Another window came to the front after {i} of {len(text)} "
                                   "characters, so typing stopped")
            special = {"\n": "enter", "\t": "tab"}.get(char)
            if special:
                system.key(special, True)
                system.key(special, False)
            else:
                system.char(char)
            time.sleep(0.006)


class Pinned:
    """Hold the pointer in place for a moment, so that a user nudging the mouse
    cannot drag Ghost's click onto something else."""

    def __init__(self, x, y):
        self.x, self.y = x, y

    def __enter__(self):
        system.pin(self.x, self.y)
        time.sleep(0.01)

    def __exit__(self, *_):
        system.unpin()


class Held:
    """Hold keys down for a with-block; always lets go, even when stopped."""

    def __init__(self, keys):
        self.keys = keys

    def __enter__(self):
        pressed = []
        try:
            for key in self.keys:
                system.key(key, True)
                pressed.append(key)
        except Exception:
            for key in reversed(pressed):
                system.key(key, False)
            raise

    def __exit__(self, *_):
        for key in reversed(self.keys):
            system.key(key, False)
