"""macOS: Quartz, AppKit, Accessibility and Vision through PyObjC.

Ghost needs three permissions in System Settings > Privacy & Security, given to the app
that starts it (Terminal, for example): Accessibility, Screen Recording and Microphone.
"""

import io
import json
import os
import platform
import plistlib
import re
import shutil
import subprocess
import tempfile
import threading
import time
from types import SimpleNamespace

import AppKit
import ApplicationServices as AX
import objc
import Quartz
from Foundation import NSData, NSMakeRect

from . import usb
from .ink import InkCanvas

OS = "macOS"
CHORD = "Control+Option"
DICTATION = ""
LAUNCHER, APP_EXAMPLE = "Applications folder", "TextEdit"
ADMIN_NOTE = ("Shortcuts on this Mac use cmd where Windows uses ctrl, such as cmd+c. Password prompts "
              "ignore your input; tell the user if you hit one.")
APPS = {"vs code": "Visual Studio Code", "vscode": "Visual Studio Code", "files": "Finder",
        "my files": "Finder", "browser": "Safari", "settings": "System Settings", "word": "Microsoft Word"}
SHORTCUTS = {"ctrl+c": "cmd+c", "ctrl+v": "cmd+v", "ctrl+x": "cmd+x", "ctrl+z": "cmd+z",
             "ctrl+y": "cmd+shift+z", "ctrl+s": "cmd+s", "ctrl+a": "cmd+a", "ctrl+t": "cmd+t",
             "ctrl+w": "cmd+w", "alt+left": "cmd+[", "alt+right": "cmd+]", "f5": "cmd+r",
             "ctrl+home": "cmd+up", "ctrl+end": "cmd+down"}
SWITCH = "cmd+tab"
PEN_KEY = "D"
SHELL = "bash"
QUIET = {"start_new_session": True}  # for commands run in the background
CATCH_ALPHA = 0.05
SPANS_MONITORS = False  # each monitor is its own space

SENSITIVE = {
    "terminal", "iterm2", "iterm", "warp", "alacritty", "kitty", "wezterm-gui", "wezterm", "ghostty", "hyper",
    "system settings", "system preferences", "activity monitor", "disk utility", "keychain access",
    "passwords", "spotlight", "raycast", "alfred", "script editor", "automator", "migration assistant",
    "1password", "bitwarden", "keepassxc", "securityagent",
}


# ---- Facts ---------------------------------------------------------------
def cannot_control():
    """Why Ghost cannot use the mouse, the keyboard and the screen here, or ''."""
    missing = []
    if not AX.AXIsProcessTrusted():
        missing.append("Accessibility")
    if not Quartz.CGPreflightScreenCaptureAccess():
        missing.append("Screen Recording")
    if not missing:
        return ""
    return (f"macOS has not allowed me {' and '.join(missing)} yet. Turn it on for the app that started me in "
            "System Settings > Privacy & Security, then restart me")


def font(size, bold=False):
    size = -round(size * 4 / 3)
    return ("Helvetica Neue", size, "bold") if bold else ("Helvetica Neue", size)


def scale():
    return 1.0  # positions are points, which macOS scales itself


def _may_activate(yes):
    """Tk brings its app to the front for every window it shows, which takes the keyboard away
    from the user's app. So Ghost is an app that cannot come to the front, except while typing
    into it. Neither kind has an icon in the Dock."""
    app = AppKit.NSApplication.sharedApplication()
    app.setActivationPolicy_(AppKit.NSApplicationActivationPolicyAccessory if yes
                             else AppKit.NSApplicationActivationPolicyProhibited)
    if yes:
        global _focus_wish
        _focus_wish = None
        app.activateIgnoringOtherApps_(True)


def prepare(root):
    _may_activate(False)
    # Ask for what is missing; macOS shows its own dialogs.
    AX.AXIsProcessTrustedWithOptions({AX.kAXTrustedCheckOptionPrompt: True})
    if not Quartz.CGPreflightScreenCaptureAccess():
        Quartz.CGRequestScreenCaptureAccess()


# ---- Screens -------------------------------------------------------------
def monitors():
    _, ids, count = Quartz.CGGetActiveDisplayList(16, None, None)
    found = []
    for i in ids[:count]:
        b = Quartz.CGDisplayBounds(i)
        found.append((i, int(b.origin.x), int(b.origin.y), int(b.size.width), int(b.size.height)))
    return sorted(found, key=lambda m: (m[1], m[2]))


def virtual_screen():
    found = monitors()
    left, top = min(m[1] for m in found), min(m[2] for m in found)
    return left, top, max(m[1] + m[3] for m in found) - left, max(m[2] + m[4] for m in found) - top


def _flip(y):
    """Cocoa measures upwards from the bottom of the main screen."""
    return Quartz.CGDisplayBounds(Quartz.CGMainDisplayID()).size.height - y


def work_bottom(handle):
    for screen in AppKit.NSScreen.screens():
        if screen.deviceDescription()["NSScreenNumber"] == handle:
            return int(_flip(screen.visibleFrame().origin.y))
    b = Quartz.CGDisplayBounds(handle)
    return int(b.origin.y + b.size.height)


def grab(bbox):
    """May have more pixels than points asked for (Retina)."""
    from PIL import Image
    left, top, right, bottom = map(int, bbox)
    with tempfile.TemporaryDirectory() as folder:
        path = os.path.join(folder, "screen.png")
        subprocess.run(["screencapture", "-x", "-t", "png", f"-R{left},{top},{right - left},{bottom - top}", path],
                       capture_output=True, timeout=20)
        if not os.path.exists(path):
            raise OSError("macOS did not allow a screenshot. Check Screen Recording in "
                          "System Settings > Privacy & Security")
        with Image.open(path) as image:
            return image.convert("RGB")


def read_text(image):
    import Vision
    buf = io.BytesIO()
    image.convert("RGB").save(buf, "PNG")
    data = NSData.dataWithBytes_length_(buf.getvalue(), len(buf.getvalue()))
    request = Vision.VNRecognizeTextRequest.alloc().init()
    request.setRecognitionLevel_(0)  # accurate
    request.setUsesLanguageCorrection_(False)  # keep codes and names as they are
    handler = Vision.VNImageRequestHandler.alloc().initWithData_options_(data, None)
    ok, problem = handler.performRequests_error_([request], None)
    if not ok:
        raise RuntimeError(f"macOS could not read the text: {problem}")
    lines = []
    for found in request.results() or []:
        box = found.boundingBox()  # 0..1, from the bottom left
        lines.append((str(found.topCandidates_(1)[0].string()),
                      (box.origin.x + box.size.width / 2) * image.width,
                      (1 - box.origin.y - box.size.height / 2) * image.height))
    return sorted(lines, key=lambda line: (round(line[2] / 8), line[1]))


# ---- Windows: (process id, window number) --------------------------------
def _on_screen():
    """App windows from front to back."""
    options = Quartz.kCGWindowListOptionOnScreenOnly | Quartz.kCGWindowListExcludeDesktopElements
    for info in Quartz.CGWindowListCopyWindowInfo(options, Quartz.kCGNullWindowID) or []:
        if info.get("kCGWindowAlpha", 1) > 0:
            yield info


def _id(info):
    return int(info["kCGWindowOwnerPID"]), int(info["kCGWindowNumber"])


def _rect(info):
    b = info["kCGWindowBounds"]
    return int(b["X"]), int(b["Y"]), int(b["X"] + b["Width"]), int(b["Y"] + b["Height"])


def foreground():
    """The front window of the app that gets the keyboard, or of the next one if that is Ghost."""
    windows = [_id(info) for info in _on_screen() if info.get("kCGWindowLayer") == 0]
    front = _front_pid()
    if front and front != os.getpid():
        return next((w for w in windows if w[0] == front), (front, 0))
    return next((w for w in windows if w[0] != os.getpid()), None)


def _front_pid():
    app = AppKit.NSWorkspace.sharedWorkspace().frontmostApplication()
    return app.processIdentifier() if app else 0


_focus_wish = None  # changes whenever somebody else should get the keyboard


def focus(window):
    global _focus_wish
    app = window and AppKit.NSRunningApplication.runningApplicationWithProcessIdentifier_(window[0])
    if not app:
        return
    ghost = AppKit.NSApplication.sharedApplication()
    if ghost.activationPolicy() != AppKit.NSApplicationActivationPolicyProhibited:
        # Step back first. Doing it later makes macOS bring Finder to the front.
        ghost.setActivationPolicy_(AppKit.NSApplicationActivationPolicyProhibited)
    wish = _focus_wish = object()
    app.activateWithOptions_(AppKit.NSApplicationActivateIgnoringOtherApps)

    def insist():
        # macOS may need asking twice. Only while Ghost is in front: any other app there
        # is one that the user has just opened.
        settled = 0
        element = AX.AXUIElementCreateApplication(window[0])
        AX.AXUIElementSetMessagingTimeout(element, 0.3)
        for _ in range(24):
            time.sleep(0.05)
            if _focus_wish is not wish:
                return
            settled = settled + 1 if _front_pid() == window[0] else 0
            if settled == 4:
                return
            if _front_pid() in (0, os.getpid()):
                # macOS may ignore a plain request from an app in the background, but not this one.
                AX.AXUIElementSetAttributeValue(element, "AXFrontmost", True)
                app.activateWithOptions_(AppKit.NSApplicationActivateIgnoringOtherApps)
    threading.Thread(target=insist, daemon=True).start()


def window_at(x, y):
    failed, element = AX.AXUIElementCopyElementAtPosition(AX.AXUIElementCreateSystemWide(), x, y, None)
    if not failed and element is not None:
        failed, pid = AX.AXUIElementGetPid(element, None)
        if not failed and pid != os.getpid():
            for info in _on_screen():
                x0, y0, x1, y1 = _rect(info)
                if _id(info)[0] == pid and x0 <= x < x1 and y0 <= y < y1:
                    return _id(info)
            return pid, 0
    for info in _on_screen():
        x0, y0, x1, y1 = _rect(info)
        if _id(info)[0] != os.getpid() and x0 <= x < x1 and y0 <= y < y1 and info.get("kCGWindowLayer", 0) < LEVEL:
            return _id(info)
    return None


def window_pid(window):
    return window[0] if window else 0


def window_exe(window):
    """The app's name, preferring one of the names listed in SENSITIVE."""
    app = window and AppKit.NSRunningApplication.runningApplicationWithProcessIdentifier_(window[0])
    if not app:
        return ""
    names = [app.localizedName()] + [url.lastPathComponent() for url in (app.executableURL(), app.bundleURL()) if url]
    names = [re.sub(r"\.app$", "", str(n).lower()) for n in names if n]
    return next((n for n in names if n in SENSITIVE), names[0] if names else "")


def window_rect(window):
    """(left, top, right, bottom)"""
    return next((_rect(info) for info in _on_screen() if _id(info) == tuple(window)), (0, 0, 0, 0))


def is_desktop(window):
    return False  # the desktop is never reported as the window in front


def fills(window, left, top, width, height):
    x0, y0, x1, y1 = window_rect(window)
    return x0 <= left and y0 <= top and x1 >= left + width and y1 >= top + height


def _attribute(element, name):
    failed, value = AX.AXUIElementCopyAttributeValue(element, name, None)
    return None if failed else value


_before = {}  # window sizes to go back to


def _element(window):
    """The accessibility object of this window: the one in the same place, else the app's current one."""
    app, place = AX.AXUIElementCreateApplication(window[0]), window_rect(window)
    for element in _attribute(app, "AXWindows") or ():
        at, size = _attribute(element, "AXPosition"), _attribute(element, "AXSize")
        if at is None or size is None:
            continue
        _, at = AX.AXValueGetValue(at, AX.kAXValueCGPointType, None)
        _, size = AX.AXValueGetValue(size, AX.kAXValueCGSizeType, None)
        if all(abs(a - b) <= 2 for a, b in zip((at.x, at.y, at.x + size.width, at.y + size.height), place)):
            return element
    return _attribute(app, "AXFocusedWindow")


def windows():
    """[(window, title)] of the app windows, front to back. macOS leaves out minimised ones."""
    return [(_id(info), f"{info.get('kCGWindowOwnerName', '')}: {info.get('kCGWindowName') or 'window'}")
            for info in _on_screen() if info.get("kCGWindowLayer") == 0 and _id(info)[0] != os.getpid()]


def raise_window(window):
    element = _element(window)
    if element is not None:
        AX.AXUIElementPerformAction(element, "AXRaise")
    focus(window)


def window_action(window, action):
    element = _element(window)
    if element is None:
        raise OSError("That window can't be controlled")
    if action == "minimise":
        AX.AXUIElementSetAttributeValue(element, "AXMinimized", True)
    elif action == "close":
        closer = _attribute(element, "AXCloseButton")
        if closer is None:
            raise OSError("That window has no close button")
        AX.AXUIElementPerformAction(closer, "AXPress")
    else:
        now = window_rect(window)
        if action == "maximise":
            _before[tuple(window)] = now
            x, y = (now[0] + now[2]) / 2, (now[1] + now[3]) / 2
            found = monitors()
            m = next((m for m in found if m[1] <= x < m[1] + m[3] and m[2] <= y < m[2] + m[4]), found[0])
            place = m[1], m[2] + 25, m[1] + m[3], work_bottom(m[0])  # 25: below the menu bar
        else:
            place = _before.pop(tuple(window), None)
            if place is None:
                return
        for name, kind, value in (
                ("AXPosition", AX.kAXValueCGPointType, Quartz.CGPointMake(place[0], place[1])),
                ("AXSize", AX.kAXValueCGSizeType, Quartz.CGSizeMake(place[2] - place[0], place[3] - place[1]))):
            AX.AXUIElementSetAttributeValue(element, name, AX.AXValueCreate(kind, value))


def place_window(window, x, y, w, h):
    element = _element(window)
    if element is None:
        raise OSError("That window can't be moved")
    for name, kind, value in (("AXPosition", AX.kAXValueCGPointType, Quartz.CGPointMake(x, y)),
                              ("AXSize", AX.kAXValueCGSizeType, Quartz.CGSizeMake(w, h))):
        AX.AXUIElementSetAttributeValue(element, name, AX.AXValueCreate(kind, value))


def show_desktop():
    subprocess.Popen(["open", "-a", "Mission Control", "--args", "1"])


# ---- Input ---------------------------------------------------------------
CODES = {"ctrl": 59, "shift": 56, "alt": 58, "super": 55, "enter": 36, "tab": 48, "esc": 53, "backspace": 51,
         "space": 49, "delete": 117, "home": 115, "end": 119, "page_up": 116, "page_down": 121, "left": 123,
         "right": 124, "down": 125, "up": 126, "caps_lock": 57, "insert": 114, "menu": 110,
         "f1": 122, "f2": 120, "f3": 99, "f4": 118, "f5": 96, "f6": 97, "f7": 98, "f8": 100, "f9": 101,
         "f10": 109, "f11": 103, "f12": 111, "f13": 105, "f14": 107, "f15": 113, "f16": 106, "f17": 64,
         "f18": 79, "f19": 80, "f20": 90}
CODES.update(zip("asdfhgzxcv", range(10)))
CODES.update(zip("bqweryt", range(11, 18)))
CODES.update(zip("123465=97-80]ou[ip", range(18, 36)))
CODES.update(zip("lj'k;\\,/nm.`", (37, 38, 39, 40, 41, 42, 43, 44, 45, 46, 47, 50)))
SHIFTED = dict(zip('~!@#$%^&*()_+{}|:"<>?', "`1234567890-=[]\\;',./"))
FLAGS = {"ctrl": Quartz.kCGEventFlagMaskControl, "shift": Quartz.kCGEventFlagMaskShift,
         "alt": Quartz.kCGEventFlagMaskAlternate, "super": Quartz.kCGEventFlagMaskCommand}
BUTTONS = {
    "left": (Quartz.kCGEventLeftMouseDown, Quartz.kCGEventLeftMouseUp, Quartz.kCGMouseButtonLeft),
    "right": (Quartz.kCGEventRightMouseDown, Quartz.kCGEventRightMouseUp, Quartz.kCGMouseButtonRight),
    "middle": (Quartz.kCGEventOtherMouseDown, Quartz.kCGEventOtherMouseUp, Quartz.kCGMouseButtonCenter),
}
_held = set()  # modifier keys Ghost is holding
_dragging = False  # left button down: moves have to be sent as drags


def _post(event, flags=None):
    if flags is None:
        flags = 0
        for name in _held:
            flags |= FLAGS[name]
    Quartz.CGEventSetFlags(event, flags)
    Quartz.CGEventPost(Quartz.kCGHIDEventTap, event)


def cursor():
    p = Quartz.CGEventGetLocation(Quartz.CGEventCreate(None))
    return int(p.x), int(p.y)


def set_cursor(x, y):
    kind = Quartz.kCGEventLeftMouseDragged if _dragging else Quartz.kCGEventMouseMoved
    _post(Quartz.CGEventCreateMouseEvent(None, kind, (x, y), Quartz.kCGMouseButtonLeft))


def pin(x, y):
    """Ignore the user's hand for a moment, so it cannot nudge a click off target."""
    Quartz.CGAssociateMouseAndMouseCursorPosition(False)
    set_cursor(x, y)


def unpin():
    Quartz.CGAssociateMouseAndMouseCursorPosition(True)


def button(name, down, clicks=1):
    global _dragging
    if name == "left":
        _dragging = down
    event = Quartz.CGEventCreateMouseEvent(None, BUTTONS[name][0 if down else 1], cursor(), BUTTONS[name][2])
    Quartz.CGEventSetIntegerValueField(event, Quartz.kCGMouseEventClickState, clicks)
    _post(event)


def wheel(direction):
    up, left = {"up": (3, 0), "down": (-3, 0), "left": (0, 3), "right": (0, -3)}[direction]
    _post(Quartz.CGEventCreateScrollWheelEvent(None, Quartz.kCGScrollEventUnitLine, 2, up, left))


def key(name, down):
    code = CODES.get(SHIFTED.get(name, name))
    if code is None:
        raise ValueError(f"This keyboard has no {name!r} key")
    if name in FLAGS:
        (_held.add if down else _held.discard)(name)
    _post(Quartz.CGEventCreateKeyboardEvent(None, code, down))


def needs_shift(char):
    """Does this character need Shift? None if the keyboard does not have it."""
    if char in SHIFTED:
        return True
    return False if char in CODES else None


def char(c):
    for down in (True, False):
        event = Quartz.CGEventCreateKeyboardEvent(None, 0, down)
        Quartz.CGEventKeyboardSetUnicodeString(event, len(c.encode("utf-16-le")) // 2, c)
        _post(event, 0)


def risky_shortcut(keys):
    """A question for the user when a shortcut is risky in any app, else None."""
    if "super" in keys and "space" in keys:
        return "Open Spotlight search?"
    if "super" in keys and keys & {"delete", "backspace"}:
        return "Press a delete shortcut? This can move files to the Trash or delete them for good."
    if "super" in keys and "q" in keys and keys & {"ctrl", "shift"}:
        return "Lock the screen or log out?"
    return None


def media(action):
    script = {"volume_up": "set volume output volume ((output volume of (get volume settings)) + 10)",
              "volume_down": "set volume output volume ((output volume of (get volume settings)) - 10)",
              "mute": "set volume with output muted", "unmute": "set volume without output muted"}.get(action)
    if script:
        done = subprocess.run(["osascript", "-e", script], capture_output=True, text=True, timeout=10)
        if done.returncode:
            raise OSError(done.stderr.strip()[:200])
        return
    code = {"play_pause": 16, "next": 17, "previous": 18}[action]
    make = AppKit.NSEvent.otherEventWithType_location_modifierFlags_timestamp_windowNumber_context_subtype_data1_data2_
    for state in (0xA, 0xB):  # down, up
        event = make(14, (0, 0), state << 8, 0, 0, None, 8, (code << 16) | (state << 8), -1)
        Quartz.CGEventPost(Quartz.kCGHIDEventTap, event.CGEvent())


def button_down():
    return bool(Quartz.CGEventSourceButtonState(Quartz.kCGEventSourceStateCombinedSessionState, Quartz.kCGMouseButtonLeft))


# ---- Voice and connected devices ------------------------------------------
def voices():
    """The English voices of this computer: [(what to pass to synthesize, name to show)]"""
    out = subprocess.run(["say", "-v", "?"], capture_output=True, text=True, timeout=20).stdout
    found = re.findall(r"^(.+?)\s+(en[_-]\w+)\s+#", out, re.M)
    return [(name, name if "(" in name else f"{name} ({language.replace('_', '-')})") for name, language in found]


def synthesize(text, chosen="", speed=1.0):
    """The spoken text as the bytes of a .wav file."""
    how = ["-r", str(round(175 * speed))] if speed != 1 else []
    if chosen and chosen in [name for name, _ in voices()]:
        how += ["-v", chosen]
    with tempfile.TemporaryDirectory() as folder:
        path = os.path.join(folder, "say.wav")
        subprocess.run(["say", *how, "-o", path, "--file-format=WAVE", "--data-format=LEI16@22050", "-f", "-"],
                       input=text.encode(), check=True, capture_output=True, timeout=60)
        with open(path, "rb") as f:
            return f.read()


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
    out = subprocess.run(["system_profiler", "-detailLevel", "mini", "SPDisplaysDataType", "SPCameraDataType", "SPAudioDataType",
                          "SPUSBDataType", "SPBluetoothDataType"], capture_output=True, text=True, timeout=40).stdout
    return "\n".join(line.rstrip() for line in out.splitlines() if line.strip())[:6000]


def _usb(tree):
    """What is plugged in, from the registry of macOS (`ioreg -a`): a tree of devices, interfaces, disks and ports."""
    found = {}

    def inside(node):
        for child in node.get("IORegistryEntryChildren", []):
            if "idVendor" in child and "idProduct" in child:
                look(child)  # plugged into this one
            else:
                yield child
                yield from inside(child)

    def look(node):
        if node.get("bDeviceClass") == 9:  # a hub: what is plugged into it is what matters
            for _ in inside(node):
                pass
            return
        does, ports, disks = [], [], []
        for part in inside(node):
            if "bInterfaceClass" in part:
                does.append(usb.ability(part["bInterfaceClass"], part.get("bInterfaceSubClass"), part.get("bInterfaceProtocol")))
            if part.get("IOCalloutDevice"):
                ports.append(part["IOCalloutDevice"])
            if part.get("BSD Name", "").startswith("disk"):
                disks.append(part["BSD Name"])
        text = lambda *names: next((str(node[n]) for n in names if node.get(n)), "")
        number, serial = f"{node['idVendor']:04x}:{node['idProduct']:04x}", text("USB Serial Number", "kUSBSerialNumberString")
        if node.get("Built-In"):
            return
        key = f"usb:{number}:{serial}"
        found[key] = usb.device(key, "USB", text("USB Product Name", "kUSBProductString"),
                                text("USB Vendor Name", "kUSBVendorString"), does + ["serial"] * bool(ports), id=number,
                                ports=sorted(set(ports)), nodes=sorted(set(disks)))
    for top in tree if isinstance(tree, list) else [tree]:
        look(top) if "idVendor" in top and "idProduct" in top else [None for _ in inside(top)]
    return list(found.values())


def _bluetooth(told):
    """From `system_profiler -json SPBluetoothDataType`."""
    found = []
    for part in told.get("SPBluetoothDataType", []):
        for name, about in ((n, a) for row in part.get("device_connected", []) for n, a in row.items()):
            address = about.get("device_address", "").replace(":", "").lower()
            kind = about.get("device_minorType", "").lower()
            does = [d for word, d in (("keyboard", "keyboard"), ("mouse", "mouse"), ("trackpad", "mouse"), ("head", "sound"),
                                      ("speaker", "sound"), ("phone", "phone")) if word in kind and kind != "headphone"]
            if "headphone" in kind:
                does = ["sound"]
            if address:
                found.append(usb.device("bluetooth:" + address, "Bluetooth", name, "", does, id=address))
    return found


_blue = [0.0, []]  # when it was asked last: that takes a second, so not every time


def connected():
    """Everything connected from outside: USB, Bluetooth and screens. See usb.device()."""
    say = lambda *a: subprocess.run(a, capture_output=True, timeout=30, stdin=subprocess.DEVNULL).stdout
    tree = say("ioreg", "-r", "-c", "IOUSBHostDevice", "-l", "-a")
    found = _usb(plistlib.loads(tree)) if tree.strip() else []
    if time.monotonic() - _blue[0] > 20 or not _blue[0]:
        _blue[:] = time.monotonic(), _bluetooth(json.loads(say("system_profiler", "-json", "SPBluetoothDataType") or b"{}"))
    found += _blue[1]
    for screen in Quartz.CGGetOnlineDisplayList(16, None, None)[1] or ():
        if not Quartz.CGDisplayIsBuiltin(screen):
            number = "-".join(f"{part(screen):x}" for part in (
                Quartz.CGDisplayVendorNumber, Quartz.CGDisplayModelNumber, Quartz.CGDisplaySerialNumber))
            found.append(usb.device("screen:" + number, "a screen port", "External monitor", "", ["screen"], id=number))
    return found


def device_folders(device):
    """Where the drives of this device are mounted."""
    said = subprocess.run(["mount"], capture_output=True, text=True, timeout=10).stdout
    return [where for what, where in re.findall(r"^/dev/(\S+) on (.+) \([^()]*\)$", said, re.M)
            if any(re.fullmatch(rf"{re.escape(disk)}(?:s\d+)*", what) for disk in device["nodes"])]


def _neighbours(route, table):
    """From what `route -n get default` and `arp -an` print."""
    router, card = re.search(r"gateway: (\d+(?:\.\d+){3})", route), re.search(r"interface: (\S+)", route)
    if not router or not card:
        return None
    rows = re.findall(r"\((\d+(?:\.\d+){3})\) at ([0-9a-f:]+) on (\S+)", table)
    return router[1], {ip: ":".join(b.zfill(2) for b in mac.split(":")) for ip, mac, on in rows if on == card[1]}


def network():
    """(address of the router, {address: hardware address} of what this computer has met), or None."""
    say = lambda *a: subprocess.run(a, capture_output=True, text=True, timeout=10).stdout
    return _neighbours(say("route", "-n", "get", "default"), say("arp", "-an"))


def network_name():
    return ""  # macOS tells this only to apps that may know where you are


def scan(folder, check):
    """macOS has no scanner that can be asked. It checks programs itself when they are opened."""
    return None


def blender():
    """Where Blender is, or None. Set GHOST_BLENDER if it is somewhere unusual."""
    places = [os.environ.get("GHOST_BLENDER", ""), shutil.which("blender") or "",
              "/Applications/Blender.app/Contents/MacOS/Blender",
              os.path.expanduser("~/Applications/Blender.app/Contents/MacOS/Blender")]
    return next((p for p in places if p and os.path.isfile(p)), None)


# ---- Apps ----------------------------------------------------------------
def installed_apps():
    """{name: path} of everything in the Applications folders."""
    apps = {"Finder": "/System/Library/CoreServices/Finder.app"}
    for folder in ("/Applications", os.path.expanduser("~/Applications"), "/System/Applications",
                   "/System/Cryptexes/App/System/Applications"):
        for sub in (folder, os.path.join(folder, "Utilities")):
            try:
                names = sorted(os.listdir(sub))
            except OSError:
                continue
            for name in names:
                if name.endswith(".app") and "uninstall" not in name.lower():
                    apps.setdefault(name[:-4], os.path.join(sub, name))
    return apps


def launch(app):
    subprocess.Popen(["open", app])


def open_path(path):
    subprocess.Popen(["open", path])


def settings_folder():
    return os.path.expanduser("~/Library/Application Support/Ghost")


def shell_command(command):
    return ["/bin/bash", "-c", command]


def user_folders():
    names = {"Desktop": "Desktop", "Documents": "Documents", "Pictures": "Pictures", "Music": "Music",
             "Videos": "Movies", "Downloads": "Downloads"}
    return {name: os.path.join(os.path.expanduser("~"), folder) for name, folder in names.items()}


def pictures_folder():
    return os.path.expanduser("~/Pictures")


# ---- Hotkeys -------------------------------------------------------------
class Hotkeys:
    """Watches the keyboard for Control+Option+letter.

    It only listens. A tap that may also block keys lost every other key on its way
    through Python, and a busy Ghost would hold up the user's typing."""

    def __init__(self, q, letters):
        self.q = q
        self.codes = {CODES[letter.lower()]: name for letter, name in letters.items()}
        self.ended = threading.Event()
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    def _run(self):
        chord = FLAGS["ctrl"] | FLAGS["alt"]
        every = chord | FLAGS["shift"] | FLAGS["super"]

        def seen(_proxy, kind, event, _info):
            if kind in (Quartz.kCGEventTapDisabledByTimeout, Quartz.kCGEventTapDisabledByUserInput):
                Quartz.CGEventTapEnable(tap, True)
                return event
            name = self.codes.get(Quartz.CGEventGetIntegerValueField(event, Quartz.kCGKeyboardEventKeycode))
            if (name and Quartz.CGEventGetFlags(event) & every == chord
                    and not Quartz.CGEventGetIntegerValueField(event, Quartz.kCGKeyboardEventAutorepeat)):
                self.q.put((name, None))
            return event

        mask = Quartz.CGEventMaskBit(Quartz.kCGEventKeyDown)
        tap = Quartz.CGEventTapCreate(Quartz.kCGSessionEventTap, Quartz.kCGHeadInsertEventTap,
                                      Quartz.kCGEventTapOptionListenOnly, mask, seen, None)
        if not tap:
            for name in self.codes.values():
                self.q.put(("hotkey_taken", name))
            return
        Quartz.CFRunLoopAddSource(Quartz.CFRunLoopGetCurrent(), Quartz.CFMachPortCreateRunLoopSource(None, tap, 0),
                                  Quartz.kCFRunLoopDefaultMode)
        Quartz.CGEventTapEnable(tap, True)
        while not self.ended.is_set():
            Quartz.CFRunLoopRunInMode(Quartz.kCFRunLoopDefaultMode, 0.25, False)
        Quartz.CGEventTapEnable(tap, False)

    def stop(self):
        self.ended.set()


# ---- Overlay windows -----------------------------------------------------
LEVEL = 1000  # above everything, including full-screen apps and the menu bar
EVERYWHERE = (AppKit.NSWindowCollectionBehaviorCanJoinAllSpaces | AppKit.NSWindowCollectionBehaviorStationary
              | AppKit.NSWindowCollectionBehaviorFullScreenAuxiliary
              | AppKit.NSWindowCollectionBehaviorIgnoresCycle)
# Since macOS 15, screenshots show even windows that ask to be left out.
HIDES = int(platform.mac_ver()[0].split(".")[0] or 0) < 15


def float_window(win, focusable=False):
    """Call on a new Tk window, before it is shown: no frame, and it only takes the keyboard if it may."""
    win.withdraw()
    if focusable:  # overrideredirect would mean that it can never have the keyboard
        win.tk.call("::tk::unsupported::MacWindowStyle", "style", win, "plain", "none")
    else:
        win.tk.call("::tk::unsupported::MacWindowStyle", "style", win, "help", "noActivates")
        win.overrideredirect(True)


def fade_window(win, opacity):
    """Show a Tk window this strongly, from 0 (hidden) to 1."""
    win.attributes("-alpha", opacity)


def style_window(win, through=False, focusable=False):
    """Set up a Tk window as part of Ghost. `through` lets clicks pass."""
    name = f"ghost{win.winfo_id()}"
    win.title(name)
    win.update_idletasks()
    for window in AppKit.NSApplication.sharedApplication().windows():
        if window.title() == name:
            # A click on a Tk window makes its app half active, and then macOS may hand the
            # keyboard to a third app. The dock underneath takes the clicks and passes them on.
            window.setIgnoresMouseEvents_(not focusable)
            window.setSharingType_(0)  # leave it out of screenshots
            window.setCollectionBehavior_(EVERYWHERE)
            window.setLevel_(LEVEL + 1)
            window.setHasShadow_(False)
    Surface.buttons = None if through or focusable else win
    _may_activate(focusable)


def give_keyboard(win):
    """Make sure typing goes to this Tk window. Returns whether it does."""
    if AppKit.NSApplication.sharedApplication().isActive():
        return True
    _may_activate(True)
    return False


def make_glass(press, drag, release, cancel):
    return None  # a nearly invisible Tk window does the job


class GhostPanel(AppKit.NSPanel):
    """Can be clicked without taking anything away from the user's app."""

    def canBecomeKeyWindow(self):
        return False


def _clear_window(x, y, w, h, view):
    window = GhostPanel.alloc().initWithContentRect_styleMask_backing_defer_(
        NSMakeRect(x, _flip(y + h), w, h), AppKit.NSWindowStyleMaskNonactivatingPanel,
        AppKit.NSBackingStoreBuffered, False)
    window.setReleasedWhenClosed_(False)
    window.setOpaque_(False)
    window.setBackgroundColor_(AppKit.NSColor.clearColor())
    window.setHasShadow_(False)
    window.setIgnoresMouseEvents_(True)
    window.setCollectionBehavior_(EVERYWHERE)
    window.setLevel_(LEVEL)
    window.setHidesOnDeactivate_(False)
    window.setContentView_(view)
    window.orderFrontRegardless()
    return window


def _color(value):
    from PIL import ImageColor
    red, green, blue = (v / 255 for v in ImageColor.getrgb(value)[:3])
    return AppKit.NSColor.colorWithSRGBRed_green_blue_alpha_(red, green, blue, 1.0)


def _wipe(rect):
    AppKit.NSColor.clearColor().set()
    AppKit.NSRectFillUsingOperation(rect, AppKit.NSCompositingOperationCopy)


class GhostInkView(AppKit.NSView):
    def isFlipped(self):
        return True

    def drawRect_(self, dirty):
        _wipe(dirty)
        ox, oy = self.offset
        for item in self.ink.items:
            x0, y0, x1, y1 = item.box()
            if AppKit.NSIntersectsRect(dirty, NSMakeRect(x0 - ox, y0 - oy, x1 - x0, y1 - y0)):
                self.draw_item(item, [(x - ox, y - oy) for x, y in zip(item.xy[0::2], item.xy[1::2])])

    @objc.python_method
    def draw_item(self, item, points):
        if item.kind == "text":
            style = {AppKit.NSFontAttributeName: AppKit.NSFont.boldSystemFontOfSize_(item.size),
                     AppKit.NSForegroundColorAttributeName: _color(item.fill)}
            text = AppKit.NSString.stringWithString_(item.text)
            size = text.sizeWithAttributes_(style)
            text.drawAtPoint_withAttributes_((points[0][0] - size.width / 2, points[0][1] - size.height / 2), style)
            return
        if item.kind == "line":
            path = AppKit.NSBezierPath.bezierPath()
            path.moveToPoint_(points[0])
            for p in points[1:]:
                path.lineToPoint_(p)
            path.setLineCapStyle_(1)  # round
            path.setLineJoinStyle_(1)
            path.setLineWidth_(item.width)
            _color(item.fill).set()
            path.stroke()
            return
        (ax, ay), (bx, by) = points
        rect = NSMakeRect(min(ax, bx), min(ay, by), abs(bx - ax), abs(by - ay))
        path = (AppKit.NSBezierPath.bezierPathWithOvalInRect_(rect) if item.kind == "oval"
                else AppKit.NSBezierPath.bezierPathWithRect_(rect))
        if item.fill:
            _color(item.fill).set()
            path.fill()
        if item.outline:
            _color(item.outline).set()
            path.setLineWidth_(item.width)
            path.stroke()


class _Ink(InkCanvas):
    def __init__(self, x, y):
        super().__init__()
        self.windows = []
        for _, left, top, w, h in monitors():
            view = GhostInkView.alloc().initWithFrame_(NSMakeRect(0, 0, w, h))
            view.ink, view.offset = self, (left - x, top - y)
            self.windows.append((_clear_window(left, top, w, h, view), view))

    def repaint(self, box):
        for _, view in self.windows:
            ox, oy = view.offset
            view.setNeedsDisplayInRect_(NSMakeRect(box[0] - ox, box[1] - oy, box[2] - box[0], box[3] - box[1]))

    def lift(self):
        for window, _ in self.windows:
            window.orderFrontRegardless()


def tend():
    """Called twice a second. Returns whether Ghost's windows have to be lifted again."""
    return False  # this system keeps them on top


def make_ink(root, x, y, w, h):
    """A click-through, see-through layer. Returns (layer with .lift(), canvas to draw on)."""
    ink = _Ink(x, y)
    return ink, ink


class GhostDockView(AppKit.NSView):
    picture = None

    def acceptsFirstMouse_(self, event):
        return True

    def drawRect_(self, dirty):
        _wipe(dirty)
        if self.picture is not None:
            Quartz.CGContextDrawImage(AppKit.NSGraphicsContext.currentContext().CGContext(),
                                      self.bounds(), self.picture)

    # Only take notes here: calling Tk from inside a Cocoa callback crashes Python.
    def mouseDown_(self, event):
        self.note(0)

    def mouseDragged_(self, event):
        self.note(1)

    def mouseUp_(self, event):
        self.note(2)

    def rightMouseDown_(self, event):
        pass

    def rightMouseUp_(self, event):
        self.note(3)

    @objc.python_method
    def note(self, kind):
        x, y = cursor()
        self.waiting.append((kind, SimpleNamespace(x_root=x, y_root=y)))


class Surface:
    """The dock's window."""

    hidden_from_capture = HIDES
    buttons = None  # the Tk window on the dock whose widgets can be clicked

    def __init__(self, root, w, h, press, drag, release, menu):
        self.size = w, h
        self.view = GhostDockView.alloc().initWithFrame_(NSMakeRect(0, 0, w, h))
        self.view.waiting = []
        self.handlers = press, drag, release, menu
        self.win = _clear_window(0, 0, w, h, self.view)
        self.win.setSharingType_(0)
        self.passing = False

    def place(self, x, y):
        self.win.setFrameOrigin_((x, _flip(y + self.size[1])))

    def through(self, on):
        self.passing = on

    def pump(self, inside):
        """Called on every animation step, with whether the mouse is over the body."""
        waiting, self.view.waiting = self.view.waiting, []
        for kind, event in waiting:
            widget = self.widget_at(event.x_root, event.y_root)
            if not widget or kind == 3:
                self.handlers[kind](event)
            elif kind != 1:
                widget.event_generate("<ButtonPress-1>" if kind == 0 else "<ButtonRelease-1>",
                                      x=event.x_root - widget.winfo_rootx(), y=event.y_root - widget.winfo_rooty())
        # Take clicks only on the body, never on the empty part around it.
        if not Quartz.CGEventSourceButtonState(Quartz.kCGEventSourceStateCombinedSessionState, 0):
            self.win.setIgnoresMouseEvents_(self.passing or not inside)

    def widget_at(self, x, y):
        """The innermost Tk widget at this place on the screen, if the dock shows buttons."""
        found, inside = None, [Surface.buttons]
        while inside:
            widget = inside.pop()
            if (widget and widget.winfo_exists() and 0 <= x - widget.winfo_rootx() < widget.winfo_width()
                    and 0 <= y - widget.winfo_rooty() < widget.winfo_height()):
                found, inside = widget, list(widget.winfo_children())
        return found

    def lift(self):
        self.win.orderFrontRegardless()

    def paint(self, image, opacity, box):
        w, h = image.size
        data = image.convert("RGBa").tobytes()
        provider = Quartz.CGDataProviderCreateWithCFData(NSData.dataWithBytes_length_(data, len(data)))
        self.view.picture = Quartz.CGImageCreate(
            w, h, 8, 32, w * 4, Quartz.CGColorSpaceCreateDeviceRGB(),
            Quartz.kCGImageAlphaPremultipliedLast, provider, None, False, Quartz.kCGRenderingIntentDefault)
        self.win.setAlphaValue_(opacity)
        self.view.setNeedsDisplay_(True)
