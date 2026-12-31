"""Linux with an X11 desktop: python-xlib, plus the tesseract program for reading text.

Wayland does not let one app control or watch the others, so on Wayland only Ghost's
own windows, voice, drawing and opening apps work; see cannot_control().
"""

import atexit
import os
import re
import select
import shlex
import shutil
import subprocess
import tempfile
import threading
import time
from types import SimpleNamespace

from PIL import Image, ImageDraw, ImageFont
from Xlib import XK, X, Xatom, display, error
from Xlib.ext import res, shape, xtest
from Xlib.protocol import event as xevent

from . import usb
from .ink import InkCanvas

OS = "Linux"
CHORD = "Ctrl+Alt"
DICTATION = ""
LAUNCHER, APP_EXAMPLE = "applications menu", "Firefox"
ADMIN_NOTE = "If nothing reacts to your input, say so: some programs do not accept it."
APPS = {"vs code": "Visual Studio Code", "vscode": "Visual Studio Code", "my files": "Files",
        "file manager": "Files", "browser": "Firefox"}
SHORTCUTS = {"ctrl+y": "ctrl+shift+z"}
SWITCH = "alt+tab"
PEN_KEY = "P"  # Ctrl+Alt+D is "show desktop" in GNOME and Xfce
SHELL = "bash"
QUIET = {"start_new_session": True}  # for commands run in the background
CATCH_ALPHA = 0.01
SPANS_MONITORS = True

SENSITIVE = {
    "gnome-terminal", "gnome-terminal-server", "org.gnome.terminal", "konsole", "org.kde.konsole", "xterm",
    "uxterm", "x-terminal-emulator", "alacritty", "kitty", "foot", "wezterm", "wezterm-gui", "terminator",
    "tilix", "xfce4-terminal", "mate-terminal", "lxterminal", "qterminal", "kgx", "ptyxis",
    "org.gnome.ptyxis", "org.gnome.console", "ghostty", "st", "urxvt", "rxvt", "gnome-control-center",
    "org.gnome.settings", "systemsettings", "systemsettings5", "gnome-disks", "gparted", "gpartedbin",
    "gnome-system-monitor", "ksysguard", "plasma-systemmonitor", "synaptic", "seahorse", "krunner", "rofi",
    "dmenu", "ulauncher", "albert", "keepassxc", "keepass", "keepass2", "1password", "bitwarden",
}

_lock = threading.RLock()  # one X connection, used from several threads
_connection = None


def _x():
    global _connection
    if _connection is None:
        try:
            _connection = display.Display()
        except Exception as e:
            raise OSError(f"Ghost needs a graphical desktop with X11 or XWayland: {e}") from None
        _connection.set_error_handler(lambda *_: None)  # windows may vanish at any moment
    return _connection


def _locked(fn):
    def run(*args, **kw):
        with _lock:
            return fn(*args, **kw)
    run.__name__, run.__doc__ = fn.__name__, fn.__doc__
    return run


def _root():
    return _x().screen().root


def _atom(name):
    return _x().intern_atom(name)


def _property(window, name):
    """The values of a window property, or []."""
    try:
        found = window.get_full_property(_atom(name), X.AnyPropertyType)
        return list(found.value) if found else []
    except error.XError:
        return []


def _window(wid):
    return _x().create_resource_object("window", wid)


# ---- Facts ---------------------------------------------------------------
def cannot_control():
    """Why Ghost cannot use the mouse, the keyboard and the screen here, or ''."""
    if os.environ.get("XDG_SESSION_TYPE") == "wayland" or os.environ.get("WAYLAND_DISPLAY"):
        return ("This desktop runs on Wayland, which doesn't let me see or control other apps. "
                "Log in with an X11 (Xorg) session for that")
    return ""


_scale = None


@_locked
def scale():
    global _scale
    if _scale is None:
        raw = _root().get_full_property(Xatom.RESOURCE_MANAGER, Xatom.STRING)
        text = raw.value if raw else ""
        text = text.decode("latin-1") if isinstance(text, bytes) else text
        found = re.search(r"^Xft\.dpi:\s*([\d.]+)", text, re.M)
        _scale = min(max(float(found[1]) / 96, 1.0), 4.0) if found else 1.0
    return _scale


def font(size, bold=False):
    size = -round(size * 4 / 3 * scale())
    return ("sans-serif", size, "bold") if bold else ("sans-serif", size)


def prepare(root):
    pass


@_locked
def _composited():
    """Is there a compositor, so that windows can be partly see-through?"""
    d = _x()
    return d.get_selection_owner(_atom(f"_NET_WM_CM_S{d.get_default_screen()}")) != X.NONE


# ---- Screens -------------------------------------------------------------
@_locked
def virtual_screen():
    g = _root().get_geometry()
    return 0, 0, g.width, g.height


@_locked
def monitors():
    d = _x()
    found = []
    if d.has_extension("XINERAMA"):
        found = [(s.x, s.y, s.width, s.height) for s in d.xinerama_query_screens().screens]
    found = sorted(set(found)) or [virtual_screen()]
    return [(m, *m) for m in found]


@_locked
def work_bottom(handle):
    x, y, w, h = handle
    area = _property(_root(), "_NET_WORKAREA")[:4]
    bottom = y + h
    if len(area) == 4 and y < area[1] + area[3] < bottom:
        bottom = area[1] + area[3]
    return bottom


def grab(bbox):
    from PIL import ImageGrab
    # Naming the display keeps Pillow from starting a desktop screenshot tool.
    return ImageGrab.grab(bbox, xdisplay=os.environ.get("DISPLAY", ":0")).convert("RGB")


def read_text(image):
    if not shutil.which("tesseract"):
        raise RuntimeError("Reading text needs the tesseract program: install the package tesseract-ocr")
    grow = 2 if image.width * image.height < 10_000_000 else 1
    with tempfile.TemporaryDirectory() as folder:
        path = os.path.join(folder, "screen.png")
        image.convert("L").resize((image.width * grow, image.height * grow), Image.LANCZOS).save(path)
        # Looking for scattered text (11) and for one block (6) each miss words the other finds.
        runs = [subprocess.Popen(["tesseract", path, "stdout", "--psm", mode, "tsv"], text=True,
                                 stdout=subprocess.PIPE, stderr=subprocess.PIPE) for mode in ("11", "6")]
        results = [run.communicate(timeout=90) for run in runs]
    if all(run.returncode for run in runs):
        raise RuntimeError("tesseract failed: " + results[0][1].strip()[:150])
    words = []
    for out, _ in results:
        for row in out.splitlines()[1:]:
            cells = row.split("\t")
            if len(cells) > 11 and cells[11].strip() and float(cells[10]) >= 40:
                x, y, w, h = (int(v) / grow for v in cells[6:10])
                words.append((float(cells[10]), cells[11].strip(), x, y, x + w, y + h))
    return join_words(words)


def join_words(words):
    """Turn (confidence, text, left, top, right, bottom) words into lines, dropping double finds."""
    kept = []
    for word in sorted(words, reverse=True):
        _, _, x0, y0, x1, y1 = word
        if not any(min(x1, k[4]) - max(x0, k[2]) > .4 * min(x1 - x0, k[4] - k[2])
                   and min(y1, k[5]) - max(y0, k[3]) > .4 * min(y1 - y0, k[5] - k[3]) for k in kept):
            kept.append(word)
    lines = []
    for _, text, x0, y0, x1, y1 in sorted(kept, key=lambda k: k[2]):
        for line in lines:
            tall = max(y1 - y0, line[4] - line[2])
            if abs((y0 + y1) - (line[2] + line[4])) < tall and -.3 * tall < x0 - line[3] < 1.2 * tall:
                line[0] += " " + text
                line[2], line[3], line[4] = min(line[2], y0), x1, max(line[4], y1)
                break
        else:
            lines.append([text, x0, y0, x1, y1])
    found = [(text, (x0 + x1) / 2, (y0 + y1) / 2) for text, x0, y0, x1, y1 in lines]
    return sorted(found, key=lambda line: (round(line[2] / 8), line[1]))


# ---- Windows -------------------------------------------------------------
@_locked
def foreground():
    active = _property(_root(), "_NET_ACTIVE_WINDOW")
    return active[0] if active and active[0] else None


def _message(window, name, *data):
    data = (list(data) + [0] * 5)[:5]
    _root().send_event(xevent.ClientMessage(window=window, client_type=_atom(name), data=(32, data)),
                       event_mask=X.SubstructureRedirectMask | X.SubstructureNotifyMask)
    _x().sync()


@_locked
def focus(window):
    if window:
        _message(_window(window), "_NET_ACTIVE_WINDOW", 2, X.CurrentTime)
        # Ghost's type box is unknown to the window manager, which may think nothing changed.
        _window(window).set_input_focus(X.RevertToParent, X.CurrentTime)
        _x().sync()


@_locked
def window_rect(window):
    try:
        w = _window(window)
        g = w.get_geometry()
        at = w.translate_coords(_root(), 0, 0)
        left, top = -at.x, -at.y
        return left, top, left + g.width, top + g.height
    except error.XError:
        return 0, 0, 0, 0


def _clients():
    """App windows from back to front."""
    stacked = _property(_root(), "_NET_CLIENT_LIST_STACKING")
    if stacked:
        return stacked
    # Xfce does not always tell the order. The frames around the windows do.
    clients, found = set(_property(_root(), "_NET_CLIENT_LIST")), []
    for top in _root().query_tree().children:
        found += _apps_in(top, clients)
    return found


def _apps_in(top, clients):
    """Which of these app windows are inside a top-level window (its frame)?"""
    try:
        return [w.id for w in (top, *top.query_tree().children) if w.id in clients]
    except error.XError:  # gone in the meantime
        return []


@_locked
def window_at(x, y):
    """The topmost app window there, including its title bar."""
    for wid in reversed(_clients()):
        hidden = _atom("_NET_WM_STATE_HIDDEN") in _property(_window(wid), "_NET_WM_STATE")
        x0, y0, x1, y1 = window_rect(wid)
        left, right, top, bottom = (_property(_window(wid), "_NET_FRAME_EXTENTS") or [0] * 4)[:4]
        if not hidden and x0 - left <= x < x1 + right and y0 - top <= y < y1 + bottom:
            return wid
    return None


@_locked
def window_pid(window):
    if not window:
        return 0
    told = _property(_window(window), "_NET_WM_PID")
    if told:
        return told[0]
    try:  # the program did not say; ask the X server who owns the window
        answer = _x().res_query_client_ids([{"client": window, "mask": res.LocalClientPIDMask}])
        return next((i.value[0] for i in answer.ids if i.value), 0)
    except (error.XError, AttributeError):
        return 0


@_locked
def window_exe(window):
    """The program's name, preferring one of the names listed in SENSITIVE."""
    if not window:
        return ""
    names = []
    try:
        names += [n.lower() for n in _window(window).get_wm_class() or ()]
    except error.XError:
        pass
    try:
        names.append(os.path.basename(os.readlink(f"/proc/{window_pid(window)}/exe")).lower())
    except OSError:
        pass
    return next((n for n in names if n in SENSITIVE), names[-1] if names else "")


@_locked
def is_desktop(window):
    kinds = _property(_window(window), "_NET_WM_WINDOW_TYPE")
    return _atom("_NET_WM_WINDOW_TYPE_DESKTOP") in kinds or _atom("_NET_WM_WINDOW_TYPE_DOCK") in kinds


@_locked
def fills(window, left, top, width, height):
    if _atom("_NET_WM_STATE_FULLSCREEN") not in _property(_window(window), "_NET_WM_STATE"):
        return False
    x0, y0, x1, y1 = window_rect(window)
    return x0 <= left and y0 <= top and x1 >= left + width and y1 >= top + height


@_locked
def window_action(window, action):
    w = _window(window)
    if action == "close":
        _message(w, "_NET_CLOSE_WINDOW", X.CurrentTime, 2)
    elif action == "minimise":
        _message(w, "WM_CHANGE_STATE", 3)  # IconicState
    else:
        _message(w, "_NET_WM_STATE", 1 if action == "maximise" else 0,
                 _atom("_NET_WM_STATE_MAXIMIZED_VERT"), _atom("_NET_WM_STATE_MAXIMIZED_HORZ"), 2)


@_locked
def windows():
    """[(window, title)] of the app windows, front to back, minimised ones too."""
    found = []
    for wid in reversed(_clients()):
        title = _property(_window(wid), "_NET_WM_NAME") or _property(_window(wid), "WM_NAME")
        if title and not is_desktop(wid) and window_pid(wid) != os.getpid():
            found.append((wid, bytes(title).decode("utf-8", "replace")))
    return found


def raise_window(window):
    """A window manager may ignore the request when another app has just taken the keyboard, so look and ask again."""
    _activate(window)
    for _ in range(4):
        end = time.monotonic() + 0.25
        while time.monotonic() < end:
            if foreground() == window:
                return
            time.sleep(0.02)
        focus(window)


@_locked
def _activate(window):
    _message(_window(window), "_NET_ACTIVE_WINDOW", 2, X.CurrentTime)


@_locked
def place_window(window, x, y, w, h):
    big = _atom("_NET_WM_STATE_MAXIMIZED_VERT") in _property(_window(window), "_NET_WM_STATE")
    if big:
        window_action(window, "restore")
    _message(_window(window), "_NET_MOVERESIZE_WINDOW", 0x2F00 | 1, x, y, w, h)  # x, y, width and height are given
    if big:
        window_action(window, "maximise")


@_locked
def show_desktop():
    _message(_root(), "_NET_SHOWING_DESKTOP", 1)


# ---- Input ---------------------------------------------------------------
BUTTONS = {"left": 1, "middle": 2, "right": 3}
KEYSYMS = {"ctrl": "Control_L", "shift": "Shift_L", "alt": "Alt_L", "super": "Super_L", "enter": "Return",
           "tab": "Tab", "esc": "Escape", "backspace": "BackSpace", "space": "space", "delete": "Delete",
           "insert": "Insert", "home": "Home", "end": "End", "page_up": "Prior", "page_down": "Next",
           "left": "Left", "up": "Up", "right": "Right", "down": "Down", "caps_lock": "Caps_Lock",
           "print": "Print", "menu": "Menu", **{f"f{n}": f"F{n}" for n in range(1, 25)}}


def _fake(kind, detail=0, x=0, y=0):
    xtest.fake_input(_x(), kind, detail, x=x, y=y)
    _x().sync()


@_locked
def cursor():
    p = _root().query_pointer()
    return p.root_x, p.root_y


@_locked
def set_cursor(x, y):
    _fake(X.MotionNotify, x=int(x), y=int(y))


def pin(x, y):
    set_cursor(x, y)  # X11 cannot hold the pointer still without also taking the click


def unpin():
    pass


@_locked
def button(name, down, clicks=1):
    _fake(X.ButtonPress if down else X.ButtonRelease, BUTTONS[name])


@_locked
def wheel(direction):
    number = {"up": 4, "down": 5, "left": 6, "right": 7}[direction]
    _fake(X.ButtonPress, number)
    _fake(X.ButtonRelease, number)


def _keysym(c):
    return ord(c) if ord(c) < 0x100 else 0x1000000 + ord(c)


def _find(c):
    """(keycode, needs shift) that types a character, or None."""
    for code, index in sorted(_x().keysym_to_keycodes(_keysym(c)), key=lambda k: k[1]):
        if index in (0, 1):
            return code, bool(index)
    return None


@_locked
def key(name, down):
    if name in KEYSYMS:
        code = _x().keysym_to_keycode(XK.string_to_keysym(KEYSYMS[name]))
    else:
        code = (_find(name) or (0,))[0]
    if not code:
        raise ValueError(f"This keyboard has no {name!r} key")
    _fake(X.KeyPress if down else X.KeyRelease, code)


@_locked
def needs_shift(char):
    """Does this character need Shift? None if the keyboard does not have it."""
    found = _find(char)
    return found[1] if found else None


_spare = None  # keycodes that type nothing
_lent = {}  # character: the spare keycode that types it, oldest first


def _lend_key(c):
    """Make a spare key type a character the keyboard does not have. It stays that way until
    Ghost quits or runs out of keys: a busy app looks the key up later than it was pressed."""
    global _spare
    d = _x()
    if _spare is None:
        first, last = d.display.info.min_keycode, d.display.info.max_keycode
        table = d.get_keyboard_mapping(first, last - first + 1)
        _spare = [first + i for i, row in enumerate(table) if not any(row)][-40:]
        if _spare:
            atexit.register(_return_keys, list(_spare))
    if c not in _lent:
        if not _spare and not _lent:
            raise OSError("No free key to type special characters with")
        code = _spare.pop() if _spare else _lent.pop(next(iter(_lent)))
        sym = _keysym(c)
        d.change_keyboard_mapping(code, [(sym, sym)])
        d.sync()
        _lent[c] = code
        time.sleep(0.08)  # let the app notice the new key
    return _lent[c]


def _return_keys(codes):
    with _lock:
        for code in codes:
            _x().change_keyboard_mapping(code, [(0, 0)])
        _x().sync()


@_locked
def char(c):
    found = _find(c)
    if found:
        code, shift = found
        if c.isalpha() and _root().query_pointer().mask & X.LockMask:
            shift = not shift  # Caps Lock is on
    else:
        code, shift = _lend_key(c), False
    if shift:
        key("shift", True)
    _fake(X.KeyPress, code)
    _fake(X.KeyRelease, code)
    if shift:
        key("shift", False)


def risky_shortcut(keys):
    """A question for the user when a shortcut is risky in any app, else None."""
    if keys == {"super"} or ("alt" in keys and "f2" in keys):
        return "Open the system search / run box?"
    if {"ctrl", "alt"} <= keys and ("t" in keys or any(re.fullmatch(r"f\d+", k) for k in keys)):
        return "Open a terminal or switch to a text console?"
    if {"ctrl", "alt"} <= keys and keys & {"delete", "backspace"}:
        return "Open the log out / shut down screen?"
    if "shift" in keys and "delete" in keys:
        return "Press Shift+Delete? This can delete files permanently."
    return None


def media(action):
    sink = "@DEFAULT_SINK@"
    command, spare = {
        "volume_up": (["pactl", "set-sink-volume", sink, "+10%"], "XF86_AudioRaiseVolume"),
        "volume_down": (["pactl", "set-sink-volume", sink, "-10%"], "XF86_AudioLowerVolume"),
        "mute": (["pactl", "set-sink-mute", sink, "1"], "XF86_AudioMute"),
        "unmute": (["pactl", "set-sink-mute", sink, "0"], None),
        "play_pause": (["playerctl", "play-pause"], "XF86_AudioPlay"),
        "next": (["playerctl", "next"], "XF86_AudioNext"),
        "previous": (["playerctl", "previous"], "XF86_AudioPrev"),
    }[action]
    if shutil.which(command[0]):
        done = subprocess.run(command, capture_output=True, text=True, timeout=10)
        if done.returncode:
            raise OSError((done.stderr.strip() or f"{command[0]} failed")[:200])
        return
    XK.load_keysym_group("xf86")
    with _lock:
        code = _x().keysym_to_keycode(XK.string_to_keysym(spare)) if spare else 0
        if not code:
            raise OSError(f"That needs the {command[0]} program")
        _fake(X.KeyPress, code)
        _fake(X.KeyRelease, code)


@_locked
def button_down():
    return bool(_root().query_pointer().mask & X.Button1Mask)


# ---- Voice and connected devices ------------------------------------------
def voices():
    """The English voices of this computer: [(what to pass to synthesize, name to show)]"""
    program = shutil.which("espeak-ng") or shutil.which("espeak")
    if not program:
        return []
    rows = subprocess.run([program, "--voices=en"], capture_output=True, text=True, timeout=20).stdout.splitlines()[1:]
    return [(row[1], row[3].replace("_", " ")) for row in map(str.split, rows) if len(row) > 3]


def synthesize(text, chosen="", speed=1.0):
    """The spoken text as the bytes of a .wav file."""
    program = shutil.which("espeak-ng") or shutil.which("espeak")
    if not program:
        raise OSError("no voice: install espeak-ng")
    return subprocess.run([program, "-v", chosen if chosen in [v for v, _ in voices()] else "en",
                           "-s", str(round(175 * speed)), "--stdin", "--stdout"], input=text.encode(), check=True,
                          capture_output=True, timeout=60).stdout


def printers():
    """[(name, is it the usual one)]"""
    if not shutil.which("lpstat"):
        return []
    say = lambda *a: subprocess.run(["lpstat", *a], capture_output=True, text=True, timeout=15).stdout
    usual = say("-d").rpartition(":")[2].strip()
    return [(name, name == usual) for name in say("-e").split()]


def print_file(path, printer, copies):
    done = subprocess.run(["lp", "-d", printer, "-n", str(copies), "--", path], capture_output=True, text=True, timeout=60)
    if done.returncode:
        raise OSError(done.stderr.strip()[:300])


def devices():
    rows = []
    for name, command in (("USB", ["lsusb"]), ("Bluetooth", ["bluetoothctl", "devices"]), ("Sound", ["aplay", "-l"]),
                          ("Drives", ["lsblk", "-o", "NAME,SIZE,TRAN,MODEL,MOUNTPOINT"])):
        if shutil.which(command[0]):
            try:
                said = subprocess.run(command, capture_output=True, text=True, timeout=10, stdin=subprocess.DEVNULL).stdout
            except subprocess.TimeoutExpired:
                continue
            if said.strip():
                rows.append(f"{name}:\n{said.strip()}")
    cameras = [f"/dev/{n}" for n in sorted(os.listdir("/dev")) if n.startswith("video")]
    return "\n".join(rows + (["Cameras: " + ", ".join(cameras)] if cameras else []))[:6000]


def _read(*parts):
    try:
        with open(os.path.join(*parts), "rb") as f:
            return f.read()
    except OSError:
        return b""


def _text(*parts):
    return _read(*parts).decode("utf-8", "replace").strip()


def _usb(root="/sys/bus/usb/devices"):
    """What is plugged in, from the files the kernel keeps about it."""
    found = []
    for port in sorted(os.listdir(root)) if os.path.isdir(root) else []:
        place = os.path.join(root, port)
        maker, model = _text(place, "idVendor"), _text(place, "idProduct")
        if not re.fullmatch(r"[\d.]+-[\d.]+", port) or not maker or _text(place, "bDeviceClass") == "09":
            continue  # an interface, or a hub
        does, ports, disks = [], [], []
        for part in os.listdir(place):
            if not part.startswith(port + ":"):
                continue
            numbers = [_text(place, part, "bInterface" + n) for n in ("Class", "SubClass", "Protocol")]
            if all(numbers):
                does.append(usb.ability(*(int(n, 16) for n in numbers)))
            for folder, inside, _ in os.walk(os.path.join(place, part)):
                ports += ["/dev/" + n for n in inside if re.fullmatch(r"tty(?:USB|ACM)\d+", n)]
                if os.path.basename(folder) == "block":
                    disks += inside
        if ports:
            does.append("serial")
        found.append(usb.device(f"usb:{maker}:{model}:{_text(place, 'serial')}", "USB", _text(place, "product"),
                                _text(place, "manufacturer"), does, id=f"{maker}:{model}",
                                ports=sorted(set(ports)), nodes=sorted(set(disks))))
    return found


def _bluetooth():
    if not shutil.which("bluetoothctl") or not os.path.isdir("/sys/class/bluetooth") or not os.listdir("/sys/class/bluetooth"):
        return []

    def say(*a):
        try:
            return subprocess.run(["bluetoothctl", *a], capture_output=True, text=True, timeout=5,
                                  stdin=subprocess.DEVNULL).stdout
        except subprocess.TimeoutExpired:
            return ""
    found = []
    for address, name in re.findall(r"^Device ([0-9A-F:]{17}) (.*)$", say("devices"), re.M):
        about = say("info", address)
        if "Paired: yes" not in about:
            continue  # only passing by
        icon = "".join(re.findall(r"Icon: (\S+)", about))
        does = [kind for word, kind in (("keyboard", "keyboard"), ("mouse", "mouse"), ("audio", "sound"), ("phone", "phone"),
                                        ("printer", "printer"), ("gaming", "controls")) if word in icon]
        plain = address.replace(":", "").lower()
        found.append(usb.device("bluetooth:" + plain, "Bluetooth", name, "", does, id=plain))
    return found


def _screens(root="/sys/class/drm"):
    found = []
    for port in sorted(os.listdir(root)) if os.path.isdir(root) else []:
        if re.search(r"-(?:eDP|LVDS|DSI)-", port):
            continue  # built in
        told = usb.monitor(_read(root, port, "edid"))
        if told and _text(root, port, "status") == "connected":
            found.append(usb.device("screen:" + told[1], "a screen port", told[0], "", ["screen"], id=told[1]))
    return found


def connected():
    """Everything connected from outside: USB, Bluetooth (paired) and screens. See usb.device()."""
    return _usb() + _bluetooth() + _screens()


def device_folders(device):
    """Where the drives of this device are mounted."""
    places = []
    for line in _text("/proc/mounts").splitlines():
        what, where = line.split()[:2]
        if any(re.fullmatch(rf"/dev/{re.escape(disk)}p?\d*", what) for disk in device["nodes"]):
            places.append(re.sub(r"\\(\d{3})", lambda m: chr(int(m[1], 8)), where))
    return places


def _neighbours(routes, table):
    """From the kernel's own tables, /proc/net/route and /proc/net/arp."""
    address = lambda n: ".".join(str(b) for b in int(n, 16).to_bytes(4, "little"))
    for row in map(str.split, routes.splitlines()[1:]):
        if len(row) > 3 and row[1] == "00000000" and int(row[3], 16) & 2:
            card, router = row[0], address(row[2])
            break
    else:
        return None
    rows = [r for r in map(str.split, table.splitlines()[1:]) if len(r) > 5]
    return router, {r[0]: r[3].lower() for r in rows if r[5] == card and int(r[2], 16) & 2}


def network():
    """(address of the router, {address: hardware address} of what this computer has met), or None."""
    return _neighbours(_text("/proc/net/route"), _text("/proc/net/arp"))


def network_name():
    if not shutil.which("nmcli"):
        return ""
    said = subprocess.run(["nmcli", "-t", "-f", "TYPE,NAME", "connection", "show", "--active"], capture_output=True,
                          text=True, timeout=10).stdout
    return next((row.partition(":")[2] for row in said.splitlines() if "wireless" in row or "ethernet" in row), "")


def scan(folder, check):
    """No virus scanner that every Linux has."""
    return None


def blender():
    """Where Blender is, or None. Set GHOST_BLENDER if it is somewhere unusual."""
    places = [os.environ.get("GHOST_BLENDER", ""), shutil.which("blender") or "", "/snap/bin/blender"]
    return next((p for p in places if p and os.path.isfile(p)), None)


# ---- Apps ----------------------------------------------------------------
def _app_folders():
    home = os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share")
    dirs = (os.environ.get("XDG_DATA_DIRS") or "/usr/local/share:/usr/share").split(":")
    extra = ["/var/lib/flatpak/exports/share", os.path.join(home, "flatpak/exports/share"),
             "/var/lib/snapd/desktop"]
    return [os.path.join(d, "applications") for d in dict.fromkeys([home, *dirs, *extra]) if d]


def _desktop_entry(path):
    entry, inside = {}, False
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            for line in f:
                line = line.strip()
                if line.startswith("["):
                    inside = line == "[Desktop Entry]"
                elif inside and "=" in line:
                    name, value = line.split("=", 1)
                    entry.setdefault(name.strip(), value.strip())
    except OSError:
        pass
    return entry


def installed_apps():
    """{name: path of its .desktop file} of everything in the applications menu."""
    apps = {}
    for folder in _app_folders():
        for here, _, files in os.walk(folder):
            for file in files:
                if not file.endswith(".desktop"):
                    continue
                path = os.path.join(here, file)
                entry = _desktop_entry(path)
                if (entry.get("Name") and entry.get("Exec") and entry.get("Type", "Application") == "Application"
                        and "true" not in (entry.get("NoDisplay"), entry.get("Hidden"))):
                    apps.setdefault(entry["Name"], path)
    return apps


def launch(app):
    if shutil.which("gio"):
        command = ["gio", "launch", app]
    else:
        entry = _desktop_entry(app)
        command = [a.replace("%%", "%") for a in shlex.split(entry["Exec"]) if not re.fullmatch(r"%[a-zA-Z]", a)]
        if entry.get("Terminal") == "true":
            command = ["x-terminal-emulator", "-e", *command]
    subprocess.Popen(command, start_new_session=True, stdin=subprocess.DEVNULL,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def open_path(path):
    subprocess.Popen(["xdg-open", path], start_new_session=True, stdin=subprocess.DEVNULL,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def settings_folder():
    return os.path.join(os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config"), "ghost")


def shell_command(command):
    return ["bash", "-c", command]


def user_folders():
    home, found = os.path.expanduser("~"), {}
    names = {"Desktop": "DESKTOP", "Documents": "DOCUMENTS", "Pictures": "PICTURES", "Music": "MUSIC",
             "Videos": "VIDEOS", "Downloads": "DOWNLOAD"}
    try:
        with open(os.path.join(os.environ.get("XDG_CONFIG_HOME") or os.path.join(home, ".config"),
                               "user-dirs.dirs"), encoding="utf-8") as f:
            told = dict(re.findall(r'^XDG_(\w+)_DIR="(.+)"', f.read(), re.M))
    except OSError:
        told = {}
    for name, key in names.items():
        folder = told.get(key, "").replace("$HOME", home).rstrip("/")
        found[name] = folder if folder and folder != home else os.path.join(home, name)
    return found


def pictures_folder():
    if shutil.which("xdg-user-dir"):
        found = subprocess.run(["xdg-user-dir", "PICTURES"], capture_output=True, text=True).stdout.strip()
        if found:
            return found
    return os.path.expanduser("~/Pictures")


# ---- Hotkeys -------------------------------------------------------------
class Hotkeys:
    """Ctrl+Alt+letter from any app. Puts (name, None) on the queue."""

    def __init__(self, q, letters):
        self.q, self.letters = q, letters
        self.ended = threading.Event()
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    def _run(self):
        d = display.Display()
        root, codes = d.screen().root, {}
        base = X.ControlMask | X.Mod1Mask
        for letter, name in self.letters.items():
            code = d.keysym_to_keycode(ord(letter.lower()))
            taken = error.CatchError(error.BadAccess)
            for locks in (0, X.LockMask, X.Mod2Mask, X.LockMask | X.Mod2Mask):  # Caps Lock, Num Lock
                root.grab_key(code, base | locks, False, X.GrabModeAsync, X.GrabModeAsync, onerror=taken)
            d.sync()
            if taken.get_error() or not code:
                self.q.put(("warn", f"Ctrl+Alt+{letter} is taken by another app"))
                self.q.put(("hotkey_taken", name))
            codes[code] = name
        released = {}
        while not self.ended.is_set():
            if not d.pending_events():
                select.select([d.fileno()], [], [], 0.25)
                continue
            e = d.next_event()
            if e.type == X.KeyRelease:
                released[e.detail] = e.time
            elif e.type == X.KeyPress and e.detail in codes and released.get(e.detail) != e.time:
                self.q.put((codes[e.detail], None))  # a held key repeats as release + press at one time
        d.close()

    def stop(self):
        self.ended.set()


# ---- Overlay windows -----------------------------------------------------
def _pass_clicks(window, boxes):
    """Limit where a window takes clicks; [] lets all of them through."""
    window.shape_rectangles(shape.SO.Set, shape.SK.Input, X.Unsorted, 0, 0, boxes)


def float_window(win, focusable=False):
    """Call on a new Tk window, before it is shown: no frame, unknown to the window manager."""
    win.withdraw()
    win.overrideredirect(True)


def fade_window(win, opacity):
    """Show a Tk window this strongly, from 0 (hidden) to 1."""
    # Shown or not, nothing in between: that needs no compositor. Hidden means off the
    # screen, because an unmapped window cannot have the keyboard.
    if opacity <= 0:
        if getattr(win, "home", None) is not None:
            return  # repeated hidden frames must not replace the original position
        win.home = win.geometry().partition("+")[2]
        win.geometry("+-9000+-9000")
    elif getattr(win, "home", None):
        win.geometry("+" + win.home)
        win.home = None


def style_window(win, through=False, focusable=False):
    """Set up a Tk window as part of Ghost. `through` lets clicks pass."""
    win.update_idletasks()
    if through:
        with _lock:
            inner = _window(win.winfo_id())
            outer = inner.query_tree().parent
            for w in (inner, outer):
                if w.id != _root().id:
                    _pass_clicks(w, [])
            _x().sync()


@_locked
def give_keyboard(win):
    """Make sure typing goes to this Tk window. Returns whether it does."""
    # Tk leaves this to the window manager, which does not know Ghost's windows.
    outer = _window(win.winfo_id()).query_tree().parent
    outer.set_input_focus(X.RevertToParent, X.CurrentTime)
    _x().sync()
    return getattr(_x().get_input_focus().focus, "id", 0) == outer.id


class _Layer:
    """A window that shows Pillow pictures with transparency. With no compositor running,
    half-transparent pixels are either shown or cut out."""

    def __init__(self, x, y, w, h, events=0):
        self.d = display.Display()
        self.d.set_error_handler(lambda *_: None)
        self.place, self.events = (x, y, w, h), events
        self.shown = False
        self._open()

    def _open(self):
        (x, y, w, h), events = self.place, self.events
        self.cut = not _composited()
        screen = self.d.screen()
        visual = None if self.cut else next(
            (v.visual_id for depth in screen.allowed_depths if depth.depth == 32
             for v in depth.visuals if v.visual_class == X.TrueColor), None)
        self.depth = 32 if visual else screen.root_depth
        visual = visual or screen.root_visual
        colormap = screen.root.create_colormap(visual, X.AllocNone)
        self.win = screen.root.create_window(
            x, y, w, h, 0, self.depth, X.InputOutput, visual, background_pixel=0, border_pixel=0,
            colormap=colormap, override_redirect=1, event_mask=events)
        self.win.set_wm_name("Ghost")
        self.win.change_property(self.d.intern_atom("_NET_WM_PID"), Xatom.CARDINAL, 32, [os.getpid()])
        self.gc = self.win.create_gc()
        _pass_clicks(self.win, [])
        if self.cut:
            self.mask = self.win.create_pixmap(w, h, 1)
            self.mask_gc = self.mask.create_gc(foreground=0, background=0)
            self.mask.fill_rectangle(self.mask_gc, 0, 0, w, h)
            self.mask_gc.change(foreground=1)
            # What lies outside the cut-out is lost when drawn, so keep it all on the side.
            self.store = self.win.create_pixmap(w, h, self.depth)
            self.win.change_attributes(background_pixmap=self.store)
            self._reshape()

    def outdated(self):
        """A compositor has started or stopped: this kind of window would now be invisible,
        or a black box. Opens the right kind; the caller has to paint and aim it again."""
        if self.cut != _composited():
            return False
        self.win.destroy()
        self._open()
        if self.shown:
            self.win.map()
        self.d.sync()
        return True

    def move(self, x, y):
        self.place = (x, y, *self.place[2:])
        self.win.configure(x=x, y=y)
        self.d.flush()

    def _reshape(self):
        self.win.shape_mask(shape.SO.Set, shape.SK.Bounding, 0, 0, self.mask)

    def show(self, on):
        if on != self.shown:
            self.shown = on
            if on:
                self.win.map()
            else:
                self.win.unmap()
            self.d.sync()

    def put(self, image, x, y):
        """Replace the pixels at (x, y) with an RGBA picture."""
        w, h = image.size
        data = image.convert("RGBa").tobytes("raw", "BGRa")
        self._send(self.store if self.cut else self.win, self.gc, X.ZPixmap, self.depth, data, w * 4, x, y, w, h)
        if self.cut:
            info = self.d.display.info
            bits = image.getchannel("A").point(lambda v: 255 if v > 110 else 0).convert("1")
            data = bits.tobytes("raw", "1;R" if info.bitmap_format_bit_order == 0 else "1")
            row, unit = (w + 7) // 8, info.bitmap_format_scanline_pad // 8
            padded = (row + unit - 1) // unit * unit
            data = b"".join(data[i * row:(i + 1) * row].ljust(padded, b"\0") for i in range(h))
            self._send(self.mask, self.mask_gc, X.XYBitmap, 1, data, padded, x, y, w, h)
            self._reshape()
            self.win.clear_area(x, y, w, h)  # paints the background, which is the store
        self.d.flush()

    @staticmethod
    def _send(target, gc, kind, depth, data, row, x, y, w, h):
        step = max(1, 200_000 // row)  # an X request holds 256 KB
        for top in range(0, h, step):
            rows = min(step, h - top)
            target.put_image(gc, x, y + top, w, rows, kind, depth, 0, data[top * row:(top + rows) * row])

    def lift(self):
        if self.shown:
            self.win.configure(stack_mode=X.Above)
            self.d.flush()


_fonts = {}


def _pil_font(size):
    size = max(6, int(size))
    if size not in _fonts:
        try:
            _fonts[size] = ImageFont.truetype("DejaVuSans-Bold.ttf", size)
        except OSError:
            _fonts[size] = ImageFont.load_default(size)
    return _fonts[size]


_tended = []  # the ink and the dock


def tend():
    """Called twice a second. Returns whether Ghost's windows have to be lifted again."""
    for part in _tended:
        part.refresh()
    with _lock:
        ours = {part.layer.win.id for part in _tended if part.layer.shown}
        clients = set(_property(_root(), "_NET_CLIENT_LIST"))
        above = False
        for top in _root().query_tree().children:
            if top.id in ours:
                above = True
            # Only app windows count. Going above a lock screen or a menu would be wrong.
            elif above and _apps_in(top, clients):
                return True
    return False


class _Ink(InkCanvas):
    def __init__(self, x, y, w, h):
        super().__init__()
        self.layer = _Layer(x, y, w, h)
        self.size = w, h
        _tended.append(self)

    def refresh(self):
        if self.layer.outdated():
            self.repaint((0, 0, *self.size))

    def lift(self):
        self.layer.lift()

    def repaint(self, box):
        x0, y0 = max(0, int(box[0])), max(0, int(box[1]))
        x1, y1 = min(self.size[0], int(box[2]) + 1), min(self.size[1], int(box[3]) + 1)
        if x1 <= x0 or y1 <= y0:
            return
        self.layer.show(bool(self.items))
        w, h = x1 - x0, y1 - y0
        k = 3 if w * h < 400_000 else 1  # smooth edges, unless it would be slow
        picture = Image.new("RGBA", (w * k, h * k), (0, 0, 0, 0))
        pen = ImageDraw.Draw(picture)
        for item in self.items:
            b = item.box()
            if b[0] < x1 and b[2] > x0 and b[1] < y1 and b[3] > y0:
                self._draw(pen, item, x0, y0, k)
        self.layer.put(picture.resize((w, h), Image.BOX) if k > 1 else picture, x0, y0)

    @staticmethod
    def _draw(pen, item, x0, y0, k):
        xy = [((x - x0) * k, (y - y0) * k) for x, y in zip(item.xy[0::2], item.xy[1::2])]
        width = max(1, round(item.width * k))
        if item.kind == "line":
            pen.line(xy, fill=item.fill, width=width, joint="curve")
            r = width / 2
            for x, y in (xy[0], xy[-1]):
                pen.ellipse((x - r, y - r, x + r, y + r), fill=item.fill)
        elif item.kind == "text":
            pen.text(xy[0], item.text, fill=item.fill, font=_pil_font(item.size * k), anchor="mm")
        else:
            (ax, ay), (bx, by) = xy
            outline_of = pen.ellipse if item.kind == "oval" else pen.rectangle
            outline_of((min(ax, bx), min(ay, by), max(ax, bx), max(ay, by)), fill=item.fill or None,
                       outline=item.outline or None, width=width)


def make_ink(root, x, y, w, h):
    """A click-through, see-through layer. Returns (layer with .lift(), canvas to draw on)."""
    ink = _Ink(x, y, w, h)
    return ink, ink


class Glass:
    """Catches the mouse for the pen. A nearly see-through window would be solid black
    without a compositor; this one has no picture at all."""

    def __init__(self, press, drag, release, cancel):
        self.press, self.drag, self.release, self.cancel = press, drag, release, cancel
        self.d = display.Display()
        self.d.set_error_handler(lambda *_: None)
        font = self.d.open_font("cursor")
        pencil = font.create_glyph_cursor(font, 86, 87, (65535,) * 3, (0, 0, 0)) if font else X.NONE
        self.win = self.d.screen().root.create_window(
            0, 0, 1, 1, 0, 0, X.InputOnly, X.CopyFromParent, override_redirect=1, cursor=pencil,
            event_mask=X.ButtonPressMask | X.ButtonReleaseMask | X.Button1MotionMask)

    def show(self, x, y, w, h):
        self.win.configure(x=x, y=y, width=w, height=h, stack_mode=X.Above)
        self.win.map()
        self.d.sync()

    def hide(self):
        self.win.unmap()
        self.d.sync()

    def pump(self):
        while self.d.pending_events():
            e = self.d.next_event()
            if e.type == X.MotionNotify:
                self.drag(SimpleNamespace(x_root=e.root_x, y_root=e.root_y))
            elif e.type in (X.ButtonPress, X.ButtonRelease) and e.detail == 1:
                act = self.press if e.type == X.ButtonPress else self.release
                act(SimpleNamespace(x_root=e.root_x, y_root=e.root_y))
            elif e.type == X.ButtonPress and e.detail == 3:
                self.cancel()


make_glass = Glass


class Surface:
    """The dock's window."""

    hidden_from_capture = False  # X11 has no way to leave a window out of screenshots

    def __init__(self, root, w, h, press, drag, release, menu):
        self.layer = _Layer(0, 0, w, h, X.ButtonPressMask | X.ButtonReleaseMask | X.Button1MotionMask)
        self.handlers = {X.ButtonPress: press, X.MotionNotify: drag, X.ButtonRelease: release}
        self.menu = menu
        self.passing = False
        self.box = None
        self.painted = None
        self.last = None
        _tended.append(self)

    def refresh(self):
        if self.layer.outdated() and self.last:
            self.painted = self.box = None
            self.paint(*self.last)

    def place(self, x, y):
        self.layer.move(int(x), int(y))

    def through(self, on):
        self.passing = on
        self._aim()

    def _aim(self):
        if self.box:
            x0, y0, x1, y1 = map(int, self.box)
            _pass_clicks(self.layer.win, [] if self.passing else [(x0, y0, x1 - x0, y1 - y0)])
            self.layer.d.flush()

    def lift(self):
        self.layer.lift()

    def pump(self, inside):
        """Called on every animation step, with whether the mouse is over the body."""
        d = self.layer.d
        while d.pending_events():
            e = d.next_event()
            if e.type == X.ButtonRelease and e.detail == 3:
                self.menu(None)
            elif e.type in self.handlers and (e.type == X.MotionNotify or e.detail == 1):
                self.handlers[e.type](SimpleNamespace(x_root=e.root_x, y_root=e.root_y))

    def paint(self, image, opacity, box):
        self.last = image.copy(), opacity, box
        if opacity < 1:
            image.putalpha(image.getchannel("A").point(lambda v: int(v * opacity)))
        self.layer.show(opacity > 0)
        # Send only what is or was in use: most of the window is empty.
        now = image.getbbox() or (0, 0, 1, 1)
        old = self.painted or now
        area = (min(now[0], old[0]), min(now[1], old[1]), max(now[2], old[2]), max(now[3], old[3]))
        self.painted = now
        self.layer.put(image.crop(area), area[0], area[1])
        if box != self.box:
            self.box = box
            self._aim()
