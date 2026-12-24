"""Windows: the Win32 API through ctypes, and the text recognition built into Windows."""

import ctypes
import json
import os
import shutil
import subprocess
import threading
import glob
import time
import tkinter as tk
import winreg
from ctypes import wintypes

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)

# Use real pixels on high-DPI screens so the overlay lines up with the mouse.
try:
    ctypes.windll.shcore.SetProcessDpiAwareness(2)
except Exception:
    try:
        user32.SetProcessDPIAware()
    except Exception:
        pass

OS = "Windows"
CHORD = "Ctrl+Alt"
DICTATION = "Win+H to speak"
LAUNCHER, APP_EXAMPLE = "Start menu", "Notepad"
ADMIN_NOTE = "Windows running as administrator ignore your input; tell the user if you hit one."
APPS = {"vs code": "Visual Studio Code", "vscode": "Visual Studio Code", "files": "File Explorer",
        "my files": "File Explorer", "explorer": "File Explorer", "browser": "Microsoft Edge"}
SHORTCUTS = {}  # the built-in commands are written with Windows shortcuts
SWITCH = "alt+tab"
PEN_KEY = "D"
SHELL = "PowerShell"
QUIET = {"creationflags": subprocess.CREATE_NO_WINDOW}  # for commands run in the background
CATCH_ALPHA = 0.01
SPANS_MONITORS = True  # one window can cover several monitors

# Programs where a wrong click or keystroke can do real damage.
SENSITIVE = {
    "cmd.exe", "powershell.exe", "pwsh.exe", "powershell_ise.exe", "windowsterminal.exe",
    "conhost.exe", "openconsole.exe", "wsl.exe", "bash.exe", "mintty.exe", "regedit.exe",
    "mmc.exe", "taskmgr.exe", "systemsettings.exe", "control.exe", "searchhost.exe",
    "searchapp.exe", "startmenuexperiencehost.exe", "keepass.exe", "keepassxc.exe",
    "1password.exe", "bitwarden.exe",
}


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


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [("biSize", wintypes.DWORD), ("biWidth", wintypes.LONG), ("biHeight", wintypes.LONG),
                ("biPlanes", wintypes.WORD), ("biBitCount", wintypes.WORD),
                ("biCompression", wintypes.DWORD), ("biSizeImage", wintypes.DWORD),
                ("biXPelsPerMeter", wintypes.LONG), ("biYPelsPerMeter", wintypes.LONG),
                ("biClrUsed", wintypes.DWORD), ("biClrImportant", wintypes.DWORD)]


class BLENDFUNCTION(ctypes.Structure):
    _fields_ = [("BlendOp", ctypes.c_byte), ("BlendFlags", ctypes.c_byte),
                ("SourceConstantAlpha", ctypes.c_ubyte), ("AlphaFormat", ctypes.c_byte)]


HWND, P = wintypes.HWND, ctypes.POINTER
WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
MONITORENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HMONITOR, wintypes.HDC,
                                     P(wintypes.RECT), wintypes.LPARAM)
for _dll, _name, _args, _result in [
    (user32, "SendInput", [wintypes.UINT, P(INPUT), ctypes.c_int], wintypes.UINT),
    (user32, "ClipCursor", [P(wintypes.RECT)], wintypes.BOOL),
    (user32, "SetCursorPos", [ctypes.c_int, ctypes.c_int], wintypes.BOOL),
    (user32, "GetCursorPos", [P(wintypes.POINT)], wintypes.BOOL),
    (user32, "GetForegroundWindow", [], HWND),
    (user32, "SetForegroundWindow", [HWND], wintypes.BOOL),
    (user32, "WindowFromPoint", [wintypes.POINT], HWND),
    (user32, "GetAncestor", [HWND, wintypes.UINT], HWND),
    (user32, "GetParent", [HWND], HWND),
    (user32, "GetWindowThreadProcessId", [HWND, P(wintypes.DWORD)], wintypes.DWORD),
    (user32, "EnumDisplayMonitors", [wintypes.HDC, P(wintypes.RECT), MONITORENUMPROC, wintypes.LPARAM], wintypes.BOOL),
    (user32, "GetMonitorInfoW", [wintypes.HMONITOR, P(MONITORINFO)], wintypes.BOOL),
    (user32, "VkKeyScanW", [wintypes.WCHAR], ctypes.c_short),
    (user32, "GetClassNameW", [HWND, wintypes.LPWSTR, ctypes.c_int], ctypes.c_int),
    (user32, "ShowWindow", [HWND, ctypes.c_int], wintypes.BOOL),
    (user32, "PostMessageW", [HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM], wintypes.BOOL),
    (user32, "GetWindowRect", [HWND, P(wintypes.RECT)], wintypes.BOOL),
    (user32, "IsZoomed", [HWND], wintypes.BOOL),
    (user32, "IsIconic", [HWND], wintypes.BOOL),
    (user32, "GetAsyncKeyState", [ctypes.c_int], ctypes.c_short),
    (user32, "SetWindowPos", [HWND, HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.UINT], wintypes.BOOL),
    (user32, "IsWindowVisible", [HWND], wintypes.BOOL),
    (user32, "EnumWindows", [WNDENUMPROC, wintypes.LPARAM], wintypes.BOOL),
    (user32, "GetWindowTextW", [HWND, wintypes.LPWSTR, ctypes.c_int], ctypes.c_int),
    (user32, "GetWindowLongW", [HWND, ctypes.c_int], ctypes.c_long),
    (user32, "SetWindowLongW", [HWND, ctypes.c_int, ctypes.c_long], ctypes.c_long),
    (user32, "SetWindowDisplayAffinity", [HWND, wintypes.DWORD], wintypes.BOOL),
    (user32, "GetDC", [HWND], wintypes.HDC),
    (user32, "ReleaseDC", [HWND, wintypes.HDC], ctypes.c_int),
    (user32, "UpdateLayeredWindow",
     [HWND, wintypes.HDC, P(wintypes.POINT), P(wintypes.SIZE), wintypes.HDC, P(wintypes.POINT),
      wintypes.COLORREF, P(BLENDFUNCTION), wintypes.DWORD], wintypes.BOOL),
    (gdi32, "CreateCompatibleDC", [wintypes.HDC], wintypes.HDC),
    (gdi32, "CreateDIBSection", [wintypes.HDC, P(BITMAPINFOHEADER), wintypes.UINT, P(ctypes.c_void_p),
                                 wintypes.HANDLE, wintypes.DWORD], wintypes.HBITMAP),
    (gdi32, "SelectObject", [wintypes.HDC, wintypes.HGDIOBJ], wintypes.HGDIOBJ),
    (kernel32, "OpenProcess", [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD], wintypes.HANDLE),
    (kernel32, "QueryFullProcessImageNameW", [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR,
                                              P(wintypes.DWORD)], wintypes.BOOL),
    (kernel32, "CloseHandle", [wintypes.HANDLE], wintypes.BOOL),
]:
    _f = getattr(_dll, _name)
    _f.argtypes, _f.restype = _args, _result


# ---- Facts ---------------------------------------------------------------
def cannot_control():
    return ""


def font(size, bold=False):
    return ("Segoe UI Semibold" if bold else "Segoe UI", size)


def scale():
    return user32.GetDpiForSystem() / 96


def prepare(root):
    pass


# ---- Screens -------------------------------------------------------------
def virtual_screen():
    """(left, top, width, height) around all monitors."""
    return tuple(user32.GetSystemMetrics(i) for i in (76, 77, 78, 79))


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


def work_bottom(handle):
    """Where the taskbar starts on this monitor."""
    info = MONITORINFO(cbSize=ctypes.sizeof(MONITORINFO))
    user32.GetMonitorInfoW(handle, ctypes.byref(info))
    return info.rcWork.bottom


def grab(bbox):
    from PIL import ImageGrab
    return ImageGrab.grab(bbox, all_screens=True).convert("RGB")


def read_text(image):
    """[(text, centre x, centre y)] of the lines in a Pillow image."""
    from PIL import Image
    from winrt.windows.graphics.imaging import BitmapPixelFormat, SoftwareBitmap
    from winrt.windows.media.ocr import OcrEngine
    from winrt.windows.storage.streams import DataWriter

    engine = OcrEngine.try_create_from_user_profile_languages()
    if engine is None:
        raise RuntimeError("Windows has no text recognition installed for your language")
    # Screen text is small; the recogniser does clearly better with it enlarged.
    limit = OcrEngine.max_image_dimension
    grow = min(2.0, limit / image.width, limit / image.height)
    size = (max(40, int(image.width * grow)), max(40, int(image.height * grow)))
    big = image.convert("RGB").resize(size, Image.LANCZOS)
    writer = DataWriter()
    writer.write_bytes(big.convert("RGBA").tobytes("raw", "BGRA"))
    bitmap = SoftwareBitmap.create_copy_from_buffer(writer.detach_buffer(), BitmapPixelFormat.BGRA8, *size)
    lines = []
    for line in engine.recognize_async(bitmap).get().lines:
        boxes = [w.bounding_rect for w in line.words]
        left, right = min(b.x for b in boxes), max(b.x + b.width for b in boxes)
        top, bottom = min(b.y for b in boxes), max(b.y + b.height for b in boxes)
        lines.append((line.text, (left + right) / 2 * image.width / size[0],
                      (top + bottom) / 2 * image.height / size[1]))
    return lines


# ---- Windows -------------------------------------------------------------
def foreground():
    return user32.GetForegroundWindow()


def focus(window):
    user32.SetForegroundWindow(window)


def window_at(x, y):
    return user32.GetAncestor(user32.WindowFromPoint(wintypes.POINT(x, y)), 2)


def window_pid(window):
    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(window, ctypes.byref(pid))
    return pid.value


def window_exe(window):
    handle = kernel32.OpenProcess(0x1000, False, window_pid(window))  # QUERY_LIMITED_INFORMATION
    if not handle:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(1024)
        size = wintypes.DWORD(1024)
        ok = kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size))
        return os.path.basename(buf.value).lower() if ok else ""
    finally:
        kernel32.CloseHandle(handle)


def window_rect(window):
    """(left, top, right, bottom)"""
    r = wintypes.RECT()
    user32.GetWindowRect(window, ctypes.byref(r))
    return r.left, r.top, r.right, r.bottom


def is_desktop(window):
    """The desktop itself or the taskbar, which are windows too."""
    name = ctypes.create_unicode_buffer(64)
    user32.GetClassNameW(window, name, 64)
    return name.value in ("Progman", "WorkerW", "Shell_TrayWnd", "Shell_SecondaryTrayWnd")


def fills(window, left, top, width, height):
    """Is this a full-screen window (not just a maximised one) on that monitor?"""
    if user32.IsZoomed(window):
        return False
    x0, y0, x1, y1 = window_rect(window)
    return x0 <= left and y0 <= top and x1 >= left + width and y1 >= top + height


def window_action(window, action):
    if action == "close":
        user32.PostMessageW(window, 0x0010, 0, 0)  # WM_CLOSE: the app can still ask to save
    else:
        user32.ShowWindow(window, {"minimise": 6, "maximise": 3, "restore": 9}[action])


def windows():
    """[(window, title)] of the app windows, front to back, minimised ones too."""
    found = []

    def look(window, _):
        title, cloaked = ctypes.create_unicode_buffer(300), wintypes.DWORD()
        user32.GetWindowTextW(window, title, 300)
        # Closed Store apps and windows on other virtual desktops stay "visible" but cloaked.
        ctypes.windll.dwmapi.DwmGetWindowAttribute(wintypes.HWND(window), 14, ctypes.byref(cloaked), 4)
        tool = user32.GetWindowLongW(window, -20) & 0x80  # WS_EX_TOOLWINDOW
        if (user32.IsWindowVisible(window) and title.value and not cloaked.value and not tool
                and not is_desktop(window) and window_pid(window) != os.getpid()):
            found.append((window, title.value))
        return True
    user32.EnumWindows(WNDENUMPROC(look), 0)
    return found


def raise_window(window):
    """Bring any window to the front, also when another app is in front now."""
    if user32.IsIconic(window):
        user32.ShowWindow(window, 9)
    _mouse(0)  # Windows only lets the program with the latest input change the front window
    user32.SetForegroundWindow(window)


def place_window(window, x, y, w, h):
    big = user32.IsZoomed(window)
    if big or user32.IsIconic(window):
        user32.ShowWindow(window, 9)
    if not user32.SetWindowPos(window, None, x, y, w, h, 0x0014):  # keep the order and the focus
        raise OSError("That window can't be moved")
    if big:
        user32.ShowWindow(window, 3)


def show_desktop():
    for name, down in (("super", True), ("d", True), ("d", False), ("super", False)):
        key(name, down)


# ---- Input ---------------------------------------------------------------
KEYUP, UNICODE, EXTENDED = 0x2, 0x4, 0x1
BUTTONS = {"left": (0x2, 0x4), "right": (0x8, 0x10), "middle": (0x20, 0x40)}
VKS = {"ctrl": 0x11, "shift": 0x10, "alt": 0x12, "super": 0x5B, "enter": 0x0D, "tab": 0x09, "esc": 0x1B,
       "backspace": 0x08, "space": 0x20, "delete": 0x2E, "insert": 0x2D, "home": 0x24, "end": 0x23,
       "page_up": 0x21, "page_down": 0x22, "left": 0x25, "up": 0x26, "right": 0x27, "down": 0x28,
       "caps_lock": 0x14, "print": 0x2C, "menu": 0x5D, **{f"f{n}": 0x6F + n for n in range(1, 25)}}
EXTENDED_VKS = {0x21, 0x22, 0x23, 0x24, 0x25, 0x26, 0x27, 0x28, 0x2C, 0x2D, 0x2E, 0x5B, 0x5D}


def _send(*inputs):
    arr = (INPUT * len(inputs))(*inputs)
    if user32.SendInput(len(inputs), arr, ctypes.sizeof(INPUT)) != len(inputs):
        raise OSError("Windows blocked the input (is an admin window or lock screen in front?)")


def _mouse(flags, data=0):
    return INPUT(type=0, mi=MOUSEINPUT(0, 0, data & 0xFFFFFFFF, flags, 0, 0))


def _vk(vk, down):
    flags = (0 if down else KEYUP) | (EXTENDED if vk in EXTENDED_VKS else 0)
    return INPUT(type=1, ki=KEYBDINPUT(vk, 0, flags, 0, 0))


def cursor():
    p = wintypes.POINT()
    user32.GetCursorPos(ctypes.byref(p))
    return p.x, p.y


def set_cursor(x, y):
    if not user32.SetCursorPos(int(x), int(y)):
        raise OSError("Windows would not move the mouse (is the PC locked?)")


def pin(x, y):
    """Hold the pointer on one pixel, so the user cannot nudge a click off target."""
    user32.ClipCursor(ctypes.byref(wintypes.RECT(x, y, x + 1, y + 1)))
    user32.SetCursorPos(x, y)


def unpin():
    user32.ClipCursor(None)


def button(name, down, clicks=1):
    _send(_mouse(BUTTONS[name][0 if down else 1]))


def wheel(direction):
    flag, amount = {"up": (0x0800, 120), "down": (0x0800, -120),
                    "right": (0x1000, 120), "left": (0x1000, -120)}[direction]
    _send(_mouse(flag, amount))


def key(name, down):
    _send(_vk(VKS[name] if name in VKS else user32.VkKeyScanW(name) & 0xFF, down))


def needs_shift(char):
    """Does this character need Shift? None if the keyboard does not have it."""
    scan = user32.VkKeyScanW(char)
    return None if scan == -1 else bool(scan & 0x100)


def char(c):
    raw = c.encode("utf-16-le")
    units = [int.from_bytes(raw[j:j + 2], "little") for j in range(0, len(raw), 2)]
    _send(*[INPUT(type=1, ki=KEYBDINPUT(0, u, UNICODE | up, 0, 0)) for u in units for up in (0, KEYUP)])


def risky_shortcut(keys):
    """A question for the user when a shortcut is risky in any app, else None."""
    if "super" in keys and keys & {"r", "x"}:
        return "Open the Windows Run box / system menu?"
    if "shift" in keys and "delete" in keys:
        return "Press Shift+Delete? This can delete files permanently."
    return None


def media(action):
    # The mute key is a switch. Volume up always unmutes, so start from there.
    up, down, mute = 0xAF, 0xAE, 0xAD
    for vk in {"volume_up": [up] * 5, "volume_down": [down] * 5, "mute": [up, down, mute],
               "unmute": [up, down], "play_pause": [0xB3], "next": [0xB0], "previous": [0xB1]}[action]:
        _send(_vk(vk, True))
        time.sleep(0.02)
        _send(_vk(vk, False))
        time.sleep(0.03)


def button_down():
    """Is the left mouse button down, or was it pressed since the last call?"""
    return bool(user32.GetAsyncKeyState(0x02 if user32.GetSystemMetrics(23) else 0x01) & 0x8001)


# ---- Voice and connected devices ------------------------------------------
def voices():
    """The English voices of this computer: [(what to pass to synthesize, name to show)]"""
    from winrt.windows.media.speechsynthesis import SpeechSynthesizer
    return [(v.display_name, f"{v.display_name.removeprefix('Microsoft ')} ({v.language})")
            for v in SpeechSynthesizer.all_voices if v.language.startswith("en")]


def synthesize(text, chosen="", speed=1.0):
    """The spoken text as the bytes of a .wav file."""
    from winrt.windows.media.speechsynthesis import SpeechSynthesizer
    from winrt.windows.storage.streams import DataReader
    voice = SpeechSynthesizer()
    english = [v for v in SpeechSynthesizer.all_voices if v.language.startswith("en")]
    if english and not voice.voice.language.startswith("en"):
        voice.voice = english[0]
    voice.voice = next((v for v in english if v.display_name == chosen), voice.voice)
    voice.options.speaking_rate = speed
    stream = voice.synthesize_text_to_stream_async(text).get()
    reader = DataReader(stream.get_input_stream_at(0))
    reader.load_async(stream.size).get()
    sound = bytearray(stream.size)
    reader.read_bytes(sound)
    return bytes(sound)


def _ask_powershell(script):
    out = subprocess.run(shell_command(script), capture_output=True, timeout=30, stdin=subprocess.DEVNULL, **QUIET)
    return out.stdout.decode("utf-8", "replace").strip()


def printers():
    """[(name, is it the usual one)]"""
    rows = _ask_powershell("Get-CimInstance Win32_Printer | % { \"$($_.Default)|$($_.Name)\" }").splitlines()
    return [(row.split("|", 1)[1], row.startswith("True")) for row in rows if "|" in row]


def print_file(path, printer, copies):
    for _ in range(copies):
        try:
            os.startfile(path, "printto", f'"{printer}"')
        except OSError:
            raise OSError("The app for this kind of file cannot print by itself. Open the file and print from there") from None


def devices():
    return _ask_powershell("""
$kinds = [ordered]@{Camera='Cameras'; Image='Cameras and scanners'; AudioEndpoint='Sound'; Bluetooth='Bluetooth (paired or built in)';
  WPD='Phones and portable devices'; Keyboard='Keyboards'; Mouse='Mice'; Net='Network adapters'; Ports='Serial ports'}
$all = Get-PnpDevice -PresentOnly -Status OK -ErrorAction SilentlyContinue
foreach ($k in $kinds.Keys) {
  $names = $all | ? { $_.Class -eq $k -and $_.FriendlyName -notmatch 'Enumerator|Protocol|Miniport|Transport|Service|Virtual|Gateway|Profile|Avrcp|Generic A' } |
    Select-Object -Expand FriendlyName -Unique | Select-Object -First 15
  if ($names) { "$($kinds[$k]): $($names -join '; ')" } }
$usb = Get-CimInstance Win32_DiskDrive | ? InterfaceType -eq 'USB' | Select-Object -Expand Model
if ($usb) { "USB drives: $($usb -join '; ')" }""")


def blender():
    """Where Blender is, or None. Set GHOST_BLENDER if it is somewhere unusual."""
    places = [os.environ.get("GHOST_BLENDER", ""), shutil.which("blender") or ""]
    for root in (os.environ.get("ProgramFiles", "C:\\Program Files"), *(f"{d}:\\" for d in "CDEFGH")):
        places += sorted(glob.glob(os.path.join(root, "Blender Foundation", "Blender*", "blender.exe")), reverse=True)
        places += sorted(glob.glob(os.path.join(root, "blender*", "blender.exe")), reverse=True)
    return next((p for p in places if p and os.path.isfile(p)), None)


# ---- Apps ----------------------------------------------------------------
def installed_apps():
    """{name: AppID} of everything in the Start menu."""
    out = subprocess.run(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command",
         "[Console]::OutputEncoding=[Text.Encoding]::UTF8;"
         "ConvertTo-Json -Compress @(Get-StartApps | Select-Object Name,AppID)"],
        capture_output=True, timeout=30, creationflags=subprocess.CREATE_NO_WINDOW)
    return {a["Name"]: a["AppID"] for a in json.loads(out.stdout.decode("utf-8-sig"))
            if "uninstall" not in a["Name"].lower()}


def launch(app):
    subprocess.Popen(["explorer.exe", "shell:AppsFolder\\" + app])


def open_path(path):
    os.startfile(path)


def settings_folder():
    return os.path.join(os.environ.get("APPDATA") or os.path.expanduser("~\\AppData\\Roaming"), "Ghost")


def shell_command(command):
    return ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command",
            "[Console]::OutputEncoding=[Text.Encoding]::UTF8;$ProgressPreference='SilentlyContinue';\n" + command]


def user_folders():
    """{name: path}; these can live elsewhere, such as in OneDrive."""
    names = {"Desktop": "Desktop", "Documents": "Personal", "Pictures": "My Pictures", "Music": "My Music",
             "Videos": "My Video", "Downloads": "{374DE290-123F-4565-9164-39C4925E467B}"}
    found = {}
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                        r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders") as key:
        for name, value in names.items():
            try:
                found[name] = os.path.expandvars(winreg.QueryValueEx(key, value)[0])
            except OSError:
                found[name] = os.path.join(os.path.expanduser("~"), name)
    return found


def pictures_folder():
    buf = ctypes.create_unicode_buffer(260)
    ctypes.windll.shell32.SHGetFolderPathW(None, 0x27, None, 0, buf)  # CSIDL_MYPICTURES
    return buf.value or os.path.expanduser("~")


# ---- Hotkeys -------------------------------------------------------------
class Hotkeys:
    """Ctrl+Alt+letter from any app. Puts (name, None) on the queue."""

    def __init__(self, q, letters):
        self.q, self.letters = q, letters
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    def _run(self):
        for i, (letter, name) in enumerate(self.letters.items(), 1):
            if not user32.RegisterHotKey(None, i, 0x1 | 0x2 | 0x4000, ord(letter)):  # alt, ctrl, no repeat
                self.q.put(("warn", f"Ctrl+Alt+{letter} is taken by another app"))
                self.q.put(("hotkey_taken", name))
        names = dict(enumerate(self.letters.values(), 1))
        msg = wintypes.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            if msg.message == 0x0312:  # WM_HOTKEY
                self.q.put((names.get(msg.wParam, ""), None))
        for i in names:
            user32.UnregisterHotKey(None, i)

    def stop(self):
        user32.PostThreadMessageW(self.thread.native_id, 0x0012, 0, 0)  # WM_QUIT


# ---- Overlay windows -----------------------------------------------------
LAYERED, TRANSPARENT, TOOLWINDOW, NOACTIVATE = 0x80000, 0x20, 0x80, 0x08000000
KEY = "#010101"  # this colour becomes fully transparent


def _handle(win):
    win.update_idletasks()
    return user32.GetParent(win.winfo_id())


def _style(win, add=0, remove=0):
    h = _handle(win)
    user32.SetWindowLongW(h, -20, (user32.GetWindowLongW(h, -20) | add) & ~remove)


def float_window(win, focusable=False):
    """Call on a new Tk window, before it is shown: no frame, no taskbar button."""
    win.withdraw()
    win.overrideredirect(True)


def fade_window(win, opacity):
    """Show a Tk window this strongly, from 0 (hidden) to 1."""
    win.attributes("-alpha", opacity)


def style_window(win, through=False, focusable=False):
    """Keep a Tk window out of the taskbar and of screenshots. `through` lets clicks pass."""
    _style(win, LAYERED | TOOLWINDOW | (TRANSPARENT if through else 0) | (0 if focusable else NOACTIVATE))
    user32.SetWindowDisplayAffinity(_handle(win), 0x11)  # WDA_EXCLUDEFROMCAPTURE


def give_keyboard(win):
    """Make sure typing goes to this Tk window. Returns whether it does."""
    return True  # Tk's own focus_force is enough here


def make_glass(press, drag, release, cancel):
    return None  # a nearly invisible Tk window does the job


def tend():
    """Called twice a second. Returns whether Ghost's windows have to be lifted again."""
    return False  # this system keeps them on top


def make_ink(root, x, y, w, h):
    """A click-through, see-through layer. Returns (layer with .lift(), canvas to draw on)."""
    ink = tk.Toplevel(root)
    ink.overrideredirect(True)
    ink.geometry(f"{w}x{h}+{x}+{y}")
    ink.configure(bg=KEY)
    ink.attributes("-topmost", True)
    ink.attributes("-transparentcolor", KEY)
    canvas = tk.Canvas(ink, bg=KEY, highlightthickness=0, width=w, height=h)
    canvas.pack(fill="both", expand=True)
    _style(ink, LAYERED | TRANSPARENT | TOOLWINDOW | NOACTIVATE)
    return ink, canvas


class Surface:
    """A per-pixel transparent window for the dock. Clicks outside the picture pass by."""

    def __init__(self, root, w, h, press, drag, release, menu):
        self.size = w, h
        self.win = tk.Toplevel(root)
        self.win.overrideredirect(True)
        self.win.attributes("-topmost", True)
        self.win.configure(cursor="hand2")
        screen = user32.GetDC(None)
        self.dc = gdi32.CreateCompatibleDC(screen)
        user32.ReleaseDC(None, screen)
        head = BITMAPINFOHEADER(biSize=ctypes.sizeof(BITMAPINFOHEADER), biWidth=w,
                                biHeight=-h, biPlanes=1, biBitCount=32)
        self.bits = ctypes.c_void_p()
        self.bitmap = gdi32.CreateDIBSection(self.dc, ctypes.byref(head), 0, ctypes.byref(self.bits), None, 0)
        gdi32.SelectObject(self.dc, self.bitmap)
        _style(self.win, LAYERED | TOOLWINDOW | NOACTIVATE)
        self.hwnd = _handle(self.win)
        self.hidden_from_capture = bool(user32.SetWindowDisplayAffinity(self.hwnd, 0x11))
        self.win.bind("<ButtonPress-1>", press)
        self.win.bind("<B1-Motion>", drag)
        self.win.bind("<ButtonRelease-1>", release)
        self.win.bind("<ButtonRelease-3>", menu)

    def place(self, x, y):
        self.win.geometry("{}x{}+{}+{}".format(*self.size, x, y))

    def through(self, on):
        _style(self.win, *((TRANSPARENT, 0) if on else (0, TRANSPARENT)))

    def lift(self):
        self.win.lift()

    def pump(self, inside):
        """Called on every animation step, with whether the mouse is over the body."""

    def paint(self, image, opacity, box):
        data = image.convert("RGBa").tobytes("raw", "BGRa")
        ctypes.memmove(self.bits, data, len(data))
        blend = BLENDFUNCTION(0, 0, int(255 * opacity), 1)
        if not user32.UpdateLayeredWindow(self.hwnd, None, None, ctypes.byref(wintypes.SIZE(*self.size)),
                                          self.dc, ctypes.byref(wintypes.POINT(0, 0)), 0,
                                          ctypes.byref(blend), 2):
            raise ctypes.WinError(ctypes.get_last_error())
