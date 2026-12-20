"""
control.py - Ghost's hands and eyes: screenshots, mouse, keyboard, opening apps.

Uses only the Win32 API (ctypes) and Pillow. Every action checks the stop event
first, so Ctrl+Alt+X halts Ghost in the middle of a click sequence or a sentence.
"""

import base64
import ctypes
import difflib
import io
import json
import math
import os
import subprocess
import time
import webbrowser
from ctypes import wintypes

import reader

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)


class Stopped(Exception):
    """The user pressed the stop key."""


# ---- Win32 declarations --------------------------------------------------
class MOUSEINPUT(ctypes.Structure):
    _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG), ("mouseData", wintypes.DWORD),
                ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD),
                ("dwExtraInfo", ctypes.c_size_t)]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD), ("dwFlags", wintypes.DWORD),
                ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]


class _INPUTUNION(ctypes.Union):
    _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT)]


class INPUT(ctypes.Structure):
    _anonymous_ = ("u",)
    _fields_ = [("type", wintypes.DWORD), ("u", _INPUTUNION)]


class MONITORINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT),
                ("rcWork", wintypes.RECT), ("dwFlags", wintypes.DWORD)]


MONITORENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HMONITOR, wintypes.HDC,
                                     ctypes.POINTER(wintypes.RECT), wintypes.LPARAM)

user32.SendInput.argtypes = [wintypes.UINT, ctypes.POINTER(INPUT), ctypes.c_int]
user32.SendInput.restype = wintypes.UINT
user32.ClipCursor.argtypes = [ctypes.POINTER(wintypes.RECT)]
user32.SetCursorPos.argtypes = [ctypes.c_int, ctypes.c_int]
user32.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
user32.GetForegroundWindow.restype = wintypes.HWND
user32.SetForegroundWindow.argtypes = [wintypes.HWND]
user32.WindowFromPoint.argtypes = [wintypes.POINT]
user32.WindowFromPoint.restype = wintypes.HWND
user32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
user32.GetAncestor.restype = wintypes.HWND
user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
user32.EnumDisplayMonitors.argtypes = [wintypes.HDC, ctypes.POINTER(wintypes.RECT),
                                       MONITORENUMPROC, wintypes.LPARAM]
user32.GetMonitorInfoW.argtypes = [wintypes.HMONITOR, ctypes.POINTER(MONITORINFO)]
user32.MonitorFromWindow.argtypes = [wintypes.HWND, wintypes.DWORD]
user32.MonitorFromWindow.restype = wintypes.HMONITOR
user32.VkKeyScanW.argtypes = [wintypes.WCHAR]
user32.VkKeyScanW.restype = ctypes.c_short
kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
kernel32.OpenProcess.restype = wintypes.HANDLE
kernel32.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD,
                                                wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]
kernel32.CloseHandle.argtypes = [wintypes.HANDLE]

KEYUP, UNICODE, EXTENDED = 0x2, 0x4, 0x1
WHEEL, HWHEEL = 0x0800, 0x1000
BUTTONS = {"left": (0x2, 0x4), "right": (0x8, 0x10), "middle": (0x20, 0x40)}

MODIFIERS = {"ctrl": 0x11, "control": 0x11, "shift": 0x10, "alt": 0x12, "super": 0x5B,
             "win": 0x5B, "cmd": 0x5B, "meta": 0x5B, "super_l": 0x5B, "control_l": 0x11,
             "alt_l": 0x12, "shift_l": 0x10}
KEYS = {"return": 0x0D, "enter": 0x0D, "kp_enter": 0x0D, "tab": 0x09, "escape": 0x1B, "esc": 0x1B,
        "backspace": 0x08, "space": 0x20, "delete": 0x2E, "del": 0x2E, "insert": 0x2D,
        "home": 0x24, "end": 0x23, "page_up": 0x21, "pageup": 0x21, "prior": 0x21,
        "page_down": 0x22, "pagedown": 0x22, "next": 0x22, "left": 0x25, "up": 0x26,
        "right": 0x27, "down": 0x28, "caps_lock": 0x14, "print": 0x2C, "menu": 0x5D,
        **{f"f{n}": 0x6F + n for n in range(1, 25)}}
CHAR_NAMES = {"minus": "-", "plus": "+", "equal": "=", "comma": ",", "period": ".", "slash": "/",
              "backslash": "\\", "semicolon": ";", "apostrophe": "'", "grave": "`",
              "bracketleft": "[", "bracketright": "]"}
EXTENDED_VKS = {0x21, 0x22, 0x23, 0x24, 0x25, 0x26, 0x27, 0x28, 0x2C, 0x2D, 0x2E, 0x5B, 0x5D}
VK_CTRL, VK_ALT, VK_SHIFT, VK_WIN, VK_DELETE = 0x11, 0x12, 0x10, 0x5B, 0x2E
OWN_HOTKEYS = {ord(c) for c in "ADZCQXM"}  # Ctrl+Alt+these belong to Ghost

# Programs where a wrong click or keystroke can do real damage. Ghost has to ask
# the user once per request before touching them.
SENSITIVE = {
    "cmd.exe", "powershell.exe", "pwsh.exe", "powershell_ise.exe", "windowsterminal.exe",
    "conhost.exe", "openconsole.exe", "wsl.exe", "bash.exe", "mintty.exe", "regedit.exe",
    "mmc.exe", "taskmgr.exe", "systemsettings.exe", "control.exe", "searchhost.exe",
    "searchapp.exe", "startmenuexperiencehost.exe", "keepass.exe", "keepassxc.exe",
    "1password.exe", "bitwarden.exe",
}


def _send(*inputs):
    arr = (INPUT * len(inputs))(*inputs)
    if user32.SendInput(len(inputs), arr, ctypes.sizeof(INPUT)) != len(inputs):
        raise OSError("Windows blocked the input (is an admin window or lock screen in front?)")


def _mouse(flags, data=0):
    return INPUT(type=0, mi=MOUSEINPUT(0, 0, data & 0xFFFFFFFF, flags, 0, 0))


def _vk(vk, up=False):
    flags = (KEYUP if up else 0) | (EXTENDED if vk in EXTENDED_VKS else 0)
    return INPUT(type=1, ki=KEYBDINPUT(vk, 0, flags, 0, 0))


def _unicode(unit, up=False):
    return INPUT(type=1, ki=KEYBDINPUT(0, unit, UNICODE | (KEYUP if up else 0), 0, 0))


def parse_keys(combo):
    """'ctrl+shift+t' -> [0x11, 0x10, 0x54]"""
    combo = combo.strip()
    parts = combo[:-2].split("+") + ["+"] if combo.endswith("++") else combo.split("+")
    if combo == "+":
        parts = ["+"]
    vks = []
    for part in parts:
        name = part.strip().lower()
        if name in MODIFIERS:
            vks.append(MODIFIERS[name])
        elif name in KEYS:
            vks.append(KEYS[name])
        else:
            char = CHAR_NAMES.get(name, name)
            scan = user32.VkKeyScanW(char) if len(char) == 1 else -1
            if scan == -1:
                raise ValueError(f"Unknown key: {part!r}")
            if scan & 0x100:
                vks.append(VK_SHIFT)
            vks.append(scan & 0xFF)
    vks = list(dict.fromkeys(vks))
    if VK_CTRL in vks and VK_ALT in vks and OWN_HOTKEYS & set(vks):
        raise ValueError("That shortcut is reserved for controlling Ghost itself")
    return vks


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


def monitors():
    """[(handle, left, top, width, height)], left to right."""
    found = []

    def add(handle, _dc, _rect, _param):
        info = MONITORINFO(cbSize=ctypes.sizeof(MONITORINFO))
        user32.GetMonitorInfoW(handle, ctypes.byref(info))
        r = info.rcMonitor
        found.append((handle, r.left, r.top, r.right - r.left, r.bottom - r.top))
        return True

    user32.EnumDisplayMonitors(None, None, MONITORENUMPROC(add), 0)
    return sorted(found, key=lambda m: (m[1], m[2]))


def active_monitor():
    """Index of the monitor showing the window the user is working in."""
    handle = user32.MonitorFromWindow(user32.GetForegroundWindow(), 1)  # 1 = fall back to primary
    return next((i for i, m in enumerate(monitors()) if m[0] == handle), 0)


def cursor_position():
    p = wintypes.POINT()
    user32.GetCursorPos(ctypes.byref(p))
    return p.x, p.y


def window_exe(hwnd):
    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    handle = kernel32.OpenProcess(0x1000, False, pid.value)  # QUERY_LIMITED_INFORMATION
    if not handle:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(1024)
        size = wintypes.DWORD(1024)
        ok = kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size))
        return os.path.basename(buf.value).lower() if ok else ""
    finally:
        kernel32.CloseHandle(handle)


def grab(bbox):
    """The pixels of a screen area (left, top, right, bottom), at full resolution."""
    from PIL import ImageGrab
    return ImageGrab.grab(bbox, all_screens=True).convert("RGB")


# ---- Opening apps --------------------------------------------------------
_apps = None


def installed_apps():
    """{name: AppID} of everything in the Start menu."""
    global _apps
    if _apps is None:
        out = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command",
             "[Console]::OutputEncoding=[Text.Encoding]::UTF8;"
             "ConvertTo-Json -Compress @(Get-StartApps | Select-Object Name,AppID)"],
            capture_output=True, timeout=30, creationflags=subprocess.CREATE_NO_WINDOW)
        data = json.loads(out.stdout.decode("utf-8-sig"))
        _apps = {a["Name"]: a["AppID"] for a in data
                 if "uninstall" not in a["Name"].lower()}
    return _apps


def find_app(name, apps):
    """The one Start menu entry `name` means, or ValueError listing close ones."""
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
    """Open a Start menu app by name, or an http(s) address. Nothing else: no
    file paths, no commands, no arguments."""
    if target.lower().startswith(("http://", "https://")):
        webbrowser.open(target)
        return f"Opened {target} in the default browser"
    apps = installed_apps()
    name = find_app(target, apps)
    subprocess.Popen(["explorer.exe", "shell:AppsFolder\\" + apps[name]])
    return f"Opened {name}"


# ---- The desktop ---------------------------------------------------------
class Desktop:
    """One monitor, addressed in the pixels of the screenshots sent to Claude."""

    def __init__(self, stop, monitor=0):
        self.stop = stop
        self.button_held = False
        self.select_monitor(monitor)

    def select_monitor(self, index):
        found = monitors()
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
        for line in reader.read(grab((left, top, right + 1, bottom + 1))):
            x, y = self.from_screen(left + line.x, top + line.y)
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
            vks = set(parse_keys(args["text"]))
            if VK_WIN in vks and vks & {ord("R"), ord("X")}:
                return None, "Open the Windows Run box / system menu?"
            if VK_SHIFT in vks and VK_DELETE in vks:
                return None, "Press Shift+Delete? This can delete files permanently."
        if name in ("type", "key", "hold_key"):
            windows = [user32.GetForegroundWindow()]
        elif name in ("left_click", "right_click", "middle_click", "double_click", "triple_click",
                      "left_click_drag", "left_mouse_down", "left_mouse_up"):
            points = [self.to_screen(args[k]) for k in ("start_coordinate", "coordinate")
                      if args.get(k)] or [cursor_position()]
            windows = [user32.GetAncestor(user32.WindowFromPoint(wintypes.POINT(*p)), 2)
                       for p in points]
        else:
            return None
        for hwnd in windows:
            exe = window_exe(hwnd)
            if exe in SENSITIVE:
                return exe, f"Let Ghost use {exe}? Mistakes there can affect your whole PC."
        return None

    def release_all(self):
        if self.button_held:
            self.button_held = False
            _send(_mouse(BUTTONS["left"][1]))

    # -- hands --
    def perform(self, name, args):
        """Run one computer-use action. Returns text, or an image block."""
        self.check()
        if name == "screenshot":
            return self.screenshot()
        if name == "zoom":
            return self.zoom(args["region"])
        if name == "cursor_position":
            return "{}, {}".format(*self.from_screen(*cursor_position()))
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
            _send(_mouse(BUTTONS["left"][0]))
        elif name == "left_mouse_up":
            self.button_held = False
            _send(_mouse(BUTTONS["left"][1]))
        elif name == "scroll":
            self._scroll(args)
        elif name == "type":
            self._type(args["text"])
        elif name == "key":
            vks = parse_keys(args["text"])
            for _ in range(max(1, min(int(args.get("repeat") or 1), 100))):
                self.check()
                with Held(vks):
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
        x, y = self.to_screen(point)
        if not user32.SetCursorPos(x, y):
            raise OSError("Windows would not move the mouse (is the PC locked?)")
        self.sleep(0.04)

    def _click(self, point, button, count, modifiers):
        if point:
            self._move(point)
        down, up = BUTTONS[button]
        with Held(parse_keys(modifiers) if modifiers else []):
            with Pinned(*(self.to_screen(point) if point else cursor_position())):
                for _ in range(count):
                    self.check()
                    _send(_mouse(down), _mouse(up))
                    time.sleep(0.05)

    def _drag(self, start, end, modifiers):
        self._move(start)
        (x0, y0), (x1, y1) = self.to_screen(start), self.to_screen(end)
        with Held(parse_keys(modifiers) if modifiers else []):
            self.button_held = True
            try:
                with Pinned(x0, y0):
                    _send(_mouse(BUTTONS["left"][0]))
                    time.sleep(0.03)
                for i in range(1, 21):
                    user32.SetCursorPos(x0 + (x1 - x0) * i // 20, y0 + (y1 - y0) * i // 20)
                    self.sleep(0.015)
                with Pinned(x1, y1):
                    self.release_all()
                    time.sleep(0.03)
            finally:
                self.release_all()

    def _scroll(self, args):
        if args.get("coordinate"):
            self._move(args["coordinate"])
        flag, sign = {"up": (WHEEL, 1), "down": (WHEEL, -1),
                      "right": (HWHEEL, 1), "left": (HWHEEL, -1)}[args["scroll_direction"]]
        with Held(parse_keys(args["text"]) if args.get("text") else []):
            for _ in range(max(0, min(int(args["scroll_amount"]), 100))):
                self.check()
                _send(_mouse(flag, 120 * sign))
                time.sleep(0.02)

    def _type(self, text):
        window = user32.GetForegroundWindow()
        text = text.replace("\r\n", "\n").replace("\r", "\n")
        for i, char in enumerate(text):
            self.check()
            if user32.GetForegroundWindow() != window:
                raise RuntimeError(f"Another window came to the front after {i} of {len(text)} "
                                   "characters, so typing stopped")
            vk = {"\n": 0x0D, "\t": 0x09}.get(char)
            if vk:
                _send(_vk(vk), _vk(vk, True))
            else:
                raw = char.encode("utf-16-le")
                units = [int.from_bytes(raw[j:j + 2], "little") for j in range(0, len(raw), 2)]
                _send(*[_unicode(u, up) for u in units for up in (False, True)])
            time.sleep(0.006)


class Pinned:
    """Lock the pointer to one pixel for a moment, so that a user nudging the mouse
    cannot drag Ghost's click onto something else."""

    def __init__(self, x, y):
        self.x, self.y = x, y

    def __enter__(self):
        user32.ClipCursor(ctypes.byref(wintypes.RECT(self.x, self.y, self.x + 1, self.y + 1)))
        user32.SetCursorPos(self.x, self.y)
        time.sleep(0.01)

    def __exit__(self, *_):
        user32.ClipCursor(None)


class Held:
    """Hold keys down for a with-block; always lets go, even when stopped."""

    def __init__(self, vks):
        self.vks = vks

    def __enter__(self):
        if self.vks:
            _send(*[_vk(v) for v in self.vks])

    def __exit__(self, *_):
        if self.vks:
            _send(*[_vk(v, True) for v in reversed(self.vks)])
