"""
dock.py - Ghost's face: a small floating logo that stretches into whatever is
needed (type box, status, message, approval card) and shrinks back afterwards.

The glass body and the logo are painted with Pillow onto a per-pixel transparent
window, so edges are smooth. Text and inputs are ordinary Tk widgets in a second
window that fades in on top once the body has opened.
"""

import ctypes
import math
import os
import random
import time
import tkinter as tk
from ctypes import wintypes

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageTk

import control
from screen_draw import (WS_EX_LAYERED, WS_EX_NOACTIVATE, WS_EX_TOOLWINDOW, WS_EX_TRANSPARENT,
                         add_exstyle, hwnd_of, remove_exstyle)

BODY = "#14151c"
TEXT, DIM = "#f2f3f7", "#8b8fa3"
CALM = ((110, 240, 255), (124, 92, 255))   # cyan to violet
ASKING = ((255, 214, 102), (255, 122, 89))  # amber to coral
WDA_EXCLUDEFROMCAPTURE = 0x11

user32 = ctypes.WinDLL("user32", use_last_error=True)
gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [("biSize", wintypes.DWORD), ("biWidth", wintypes.LONG), ("biHeight", wintypes.LONG),
                ("biPlanes", wintypes.WORD), ("biBitCount", wintypes.WORD),
                ("biCompression", wintypes.DWORD), ("biSizeImage", wintypes.DWORD),
                ("biXPelsPerMeter", wintypes.LONG), ("biYPelsPerMeter", wintypes.LONG),
                ("biClrUsed", wintypes.DWORD), ("biClrImportant", wintypes.DWORD)]


class BLENDFUNCTION(ctypes.Structure):
    _fields_ = [("BlendOp", ctypes.c_byte), ("BlendFlags", ctypes.c_byte),
                ("SourceConstantAlpha", ctypes.c_ubyte), ("AlphaFormat", ctypes.c_byte)]


user32.GetDC.argtypes, user32.GetDC.restype = [wintypes.HWND], wintypes.HDC
user32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
user32.UpdateLayeredWindow.argtypes = [
    wintypes.HWND, wintypes.HDC, ctypes.POINTER(wintypes.POINT), ctypes.POINTER(wintypes.SIZE),
    wintypes.HDC, ctypes.POINTER(wintypes.POINT), wintypes.COLORREF,
    ctypes.POINTER(BLENDFUNCTION), wintypes.DWORD]
user32.SetWindowDisplayAffinity.argtypes = [wintypes.HWND, wintypes.DWORD]
user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
user32.IsZoomed.argtypes = [wintypes.HWND]
user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
gdi32.CreateCompatibleDC.argtypes, gdi32.CreateCompatibleDC.restype = [wintypes.HDC], wintypes.HDC
gdi32.CreateDIBSection.argtypes = [wintypes.HDC, ctypes.POINTER(BITMAPINFOHEADER), wintypes.UINT,
                                   ctypes.POINTER(ctypes.c_void_p), wintypes.HANDLE, wintypes.DWORD]
gdi32.CreateDIBSection.restype = wintypes.HBITMAP
gdi32.SelectObject.argtypes, gdi32.SelectObject.restype = [wintypes.HDC, wintypes.HGDIOBJ], wintypes.HGDIOBJ


# ---- Painting ------------------------------------------------------------
def mix(a, b, t):
    return tuple(int(x + (y - x) * t) for x, y in zip(a, b))


def gradient(size, colors, mood=0.0):
    """Diagonal two-colour blend. `mood` 0 = calm colours, 1 = asking colours."""
    a, b = (mix(CALM[i], ASKING[i], mood) for i in (0, 1)) if colors is None else colors
    tiny = Image.new("RGB", (2, 2))
    tiny.putdata([a, mix(a, b, .55), mix(a, b, .45), b])
    return tiny.resize(size, Image.BILINEAR)


def draw_logo(size, phase=0.0, blink=0.0, look=(0.0, 0.0), mood=0.0):
    """The Ghost mark: a dome with a rippling hem and two watchful eyes."""
    n = size * 4
    mask = Image.new("L", (n, n))
    r, cx, cy, hem = .35, .5, .43, .83
    points = [(cx + r * math.cos(a), cy + r * math.sin(a))
              for a in (math.pi + math.pi * i / 40 for i in range(41))]
    points += [(cx + r - 2 * r * i / 48,
                hem + .05 * math.cos(math.tau * 2.5 * i / 48 + phase)) for i in range(49)]
    ImageDraw.Draw(mask).polygon([(x * n, y * n) for x, y in points], fill=255)
    logo = gradient((n, n), None, mood).convert("RGBA")
    shine = Image.new("L", (n, n))
    ImageDraw.Draw(shine).ellipse((.2 * n, .1 * n, .58 * n, .42 * n), fill=95)
    logo.paste((255, 255, 255), (0, 0), shine.filter(ImageFilter.GaussianBlur(n * .06)))
    pen = ImageDraw.Draw(logo)
    ew, eh = .052, max(.012, (.088 + .012 * mood) * (1 - blink))
    for side in (-1, 1):
        x, y = cx + side * .125 + look[0] * .045, cy + .03 + look[1] * .04
        pen.ellipse(((x - ew) * n, (y - eh) * n, (x + ew) * n, (y + eh) * n), fill=(18, 18, 30))
        if blink < .4:
            pen.ellipse(((x - .006) * n, (y - eh * .62) * n, (x + .028) * n, (y - eh * .62 + .034) * n),
                        fill=(255, 255, 255))
    logo.putalpha(mask)
    return logo.resize((size, size), Image.LANCZOS)


def rounded(size, box, radius):
    """Smooth rounded-rectangle mask."""
    k = 3
    mask = Image.new("L", (size[0] * k, size[1] * k))
    ImageDraw.Draw(mask).rounded_rectangle([v * k for v in box], radius * k, fill=255)
    return mask.resize(size, Image.BOX)


def draw_body(w, h, margin, glow, mood, scale=1.0):
    """Dark glass with a thin gradient rim, a soft shadow and a coloured glow."""
    size = (int(math.ceil(w)) + 2 * margin, int(math.ceil(h)) + 2 * margin)
    box = (margin, margin, margin + w, margin + h)
    radius = min(h / 2, 28 * scale)
    outer = rounded(size, box, radius)
    rim = 1.5 * scale
    inner = rounded(size, (box[0] + rim, box[1] + rim, box[2] - rim, box[3] - rim), radius - rim)
    small = outer.resize((max(1, size[0] // 4), max(1, size[1] // 4)), Image.BILINEAR)
    soft = small.filter(ImageFilter.GaussianBlur(margin / 11)).resize(size, Image.BILINEAR)
    colors = gradient(size, None, mood)
    halo = colors.convert("RGBA")
    halo.putalpha(soft.point(lambda v: int(v * glow)))
    out = Image.new("RGBA", size, (0, 0, 0, 0))
    shadow = Image.new("RGBA", size, (0, 0, 0, 255))
    shadow.putalpha(ImageChops.offset(soft, 0, int(4 * scale)).point(lambda v: int(v * .45)))
    out = Image.alpha_composite(Image.alpha_composite(out, shadow), halo)
    out.paste(colors, (0, 0), outer)
    # Paste leaves the rim's soft edge too transparent or too strong; set it directly.
    out.putalpha(ImageChops.lighter(out.getchannel("A"), outer))
    out.paste(BODY, (0, 0), inner)
    return out


def button(parent, text, colors, command, scale):
    """A pill button drawn smoothly on the body colour."""
    font = ("Segoe UI Semibold", 10)
    label = tk.Label(parent, text=text, font=font, fg=BODY if colors else TEXT, bg=BODY,
                     compound="center", bd=0, cursor="hand2")
    w, h = label.winfo_reqwidth() + int(36 * scale), int(34 * scale)

    def face(light):
        fill = gradient((w, h), [mix(c, (255, 255, 255), light) for c in colors] if colors
                        else [mix((46, 48, 62), (255, 255, 255), light)] * 2)
        img = Image.new("RGB", (w, h), BODY)
        img.paste(fill, (0, 0), rounded((w, h), (0, 0, w, h), h / 2))
        return ImageTk.PhotoImage(img, master=parent)

    label.faces = face(0), face(.14)
    label.configure(image=label.faces[0])
    label.bind("<Enter>", lambda e: label.configure(image=label.faces[1]))
    label.bind("<Leave>", lambda e: label.configure(image=label.faces[0]))
    label.bind("<ButtonRelease-1>", lambda e: command()
               if 0 <= e.x < label.winfo_width() and 0 <= e.y < label.winfo_height() else None)
    label.press = command
    return label


class Spring:
    """A value that glides to its target with a little bounce."""

    def __init__(self, value, stiffness=300.0, damping=25.0):
        self.value = self.target = value
        self.speed, self.stiffness, self.damping = 0.0, stiffness, damping

    def step(self, dt):
        for _ in range(4):
            self.speed += ((self.target - self.value) * self.stiffness
                           - self.speed * self.damping) * dt / 4
            self.value += self.speed * dt / 4
        if abs(self.target - self.value) < .002 and abs(self.speed) < .02:
            self.value, self.speed = self.target, 0.0

    def near(self, distance):
        return abs(self.target - self.value) <= distance


# ---- The dock ------------------------------------------------------------
class Dock:
    def __init__(self, root, on_click, monitor=0):
        self.root, self.on_click = root, on_click
        self.s = user32.GetDpiForSystem() / 96
        self.W, self.H, self.margin = self.px(720), self.px(420), self.px(26)
        self.rest_size = self.px(54)

        self.kind = "rest"
        self.w, self.h = Spring(self.rest_size), Spring(self.rest_size, 340, 27)
        self.mood = Spring(0.0, 160, 25)
        self.seen = Spring(0.0, 160, 25)
        self.seen.target = 1.0
        self.look = [Spring(0.0, 120, 22), Spring(0.0, 120, 22)]
        self.content = None
        self.fade = 0.0
        self.timer = None
        self.next_blink = time.perf_counter() + 2
        self.last = time.perf_counter()
        self.last_check = 0.0
        self.last_frame = None
        self.mic = None  # a voice.Listener while voice is on
        self.along = 0.5  # where the dock rests along the bottom edge, 0..1

        self.win = tk.Toplevel(root)
        self.win.overrideredirect(True)
        self.win.attributes("-topmost", True)
        self.win.configure(cursor="hand2")
        self._make_surface()
        self.set_monitor(monitor)
        self.style = WS_EX_LAYERED | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE
        add_exstyle(self.win, self.style)
        self.hwnd = hwnd_of(self.win)
        self.hidden_from_capture = bool(user32.SetWindowDisplayAffinity(self.hwnd, WDA_EXCLUDEFROMCAPTURE))
        self.drag = None
        self.win.bind("<ButtonPress-1>", self._press)
        self.win.bind("<B1-Motion>", self._drag)
        self.win.bind("<ButtonRelease-1>", self._release)
        self.tick()

    def px(self, v):
        return int(round(v * self.s))

    # -- position --
    def set_monitor(self, index):
        found = control.monitors()
        self.handle, self.left, self.top, self.mw, self.mh = found[min(index, len(found) - 1)]
        info = control.MONITORINFO(cbSize=ctypes.sizeof(control.MONITORINFO))
        control.user32.GetMonitorInfoW(self.handle, ctypes.byref(info))
        self.floor = info.rcWork.bottom  # top of the taskbar
        self._place()

    def _place(self):
        half = self.rest_size / 2 + self.px(10)
        self.anchor = self.left + half + (self.mw - 2 * half) * self.along
        self.x = int(min(max(self.anchor - self.W / 2, self.left), self.left + self.mw - self.W))
        self.y = self.floor - self.H
        self.win.geometry(f"{self.W}x{self.H}+{self.x}+{self.y}")

    def body_box(self, w, h):
        """The body inside the window, kept on screen however wide it gets."""
        edge = w / 2 + self.px(12)
        cx = min(max(self.anchor - self.x, edge), self.W - edge)
        bottom = self.H - self.px(16)
        return cx - w / 2, bottom - h, cx + w / 2, bottom

    # -- clicking and dragging the resting logo --
    def _press(self, e):
        self.drag = (e.x_root, self.along, False)

    def _drag(self, e):
        if not self.drag or self.kind != "rest":
            return
        start, along, moved = self.drag
        if moved or abs(e.x_root - start) > self.px(5):
            self.drag = (start, along, True)
            self.along = min(max(along + (e.x_root - start) / (self.mw - self.rest_size - self.px(20)), 0), 1)
            self._place()

    def _release(self, e):
        drag, self.drag = self.drag, None
        if drag and not drag[2]:
            self.on_click()

    # -- states --
    def show(self, kind, build, ms=None, asking=False, clickable=False, focus=False):
        """Stretch into a panel. `build(frame)` fills it with widgets."""
        self._cancel_timer()
        self._drop_content()
        self.kind = kind
        self.mood.target = 1.0 if asking else 0.0
        self.seen.target = 1.0
        win = self.content = tk.Toplevel(self.root)
        win.withdraw()
        win.overrideredirect(True)
        win.configure(bg=BODY)
        win.attributes("-topmost", True)
        win.attributes("-alpha", 0.0)
        frame = tk.Frame(win, bg=BODY)
        frame.pack(fill="both", expand=True)
        build(frame)
        win.update_idletasks()
        cw, ch = win.winfo_reqwidth(), win.winfo_reqheight()
        self.w.target = self.px(66) + cw + self.px(24)
        self.h.target = max(self.px(58), ch + self.px(28))
        x0, y0, _, y1 = self.body_box(self.w.target, self.h.target)
        win.geometry(f"{cw}x{ch}+{self.x + int(x0) + self.px(66)}"
                     f"+{self.y + int((y0 + y1 - ch) / 2)}")
        win.deiconify()
        through = 0 if clickable else WS_EX_TRANSPARENT
        add_exstyle(win, WS_EX_LAYERED | WS_EX_TOOLWINDOW | through | (0 if focus else WS_EX_NOACTIVATE))
        user32.SetWindowDisplayAffinity(hwnd_of(win), WDA_EXCLUDEFROMCAPTURE)
        # While Ghost works its own clicks must pass straight through the dock.
        (remove_exstyle if clickable else add_exstyle)(self.win, WS_EX_TRANSPARENT)
        self.fade = 0.0
        if ms:
            self.timer = self.root.after(ms, self.rest)

    def rest(self):
        """Shrink back to the logo."""
        self._cancel_timer()
        self._drop_content()
        self.kind = "rest"
        self.mood.target = 0.0
        self.w.target = self.h.target = self.rest_size
        remove_exstyle(self.win, WS_EX_TRANSPARENT)

    def lift(self):
        self.win.lift()
        if self.content:
            self.content.lift()

    def _cancel_timer(self):
        if self.timer:
            self.root.after_cancel(self.timer)
            self.timer = None

    def _drop_content(self):
        if self.content:
            self.content.destroy()
            self.content = None

    # -- animation --
    def _fullscreen_app(self):
        """Is a video, game or slideshow covering this monitor?"""
        hwnd = control.user32.GetForegroundWindow()
        if not hwnd or user32.IsZoomed(hwnd):  # maximised is not full screen
            return False
        owner = wintypes.DWORD()
        control.user32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
        if owner.value == os.getpid():
            return False  # Ghost's own layers span the screen
        name = ctypes.create_unicode_buffer(64)
        user32.GetClassNameW(hwnd, name, 64)
        if name.value in ("Progman", "WorkerW"):
            return False  # the desktop itself
        r = wintypes.RECT()
        user32.GetWindowRect(hwnd, ctypes.byref(r))
        return (r.left <= self.left and r.top <= self.top
                and r.right >= self.left + self.mw and r.bottom >= self.top + self.mh)

    def tick(self):
        now = time.perf_counter()
        dt, self.last = min(now - self.last, .04), now
        if now - self.last_check > .5:
            self.last_check = now
            self.seen.target = 0.0 if self.kind == "rest" and self._fullscreen_app() else 1.0
        x0, y0, x1, y1 = self.body_box(self.w.value, self.h.value)
        mx, my = control.cursor_position()
        dx, dy = mx - (self.x + x0 + self.px(30)), my - (self.y + (y0 + y1) / 2)
        far = max(math.hypot(dx, dy), self.px(120))
        self.look[0].target, self.look[1].target = round(dx / far, 1), round(dy / far, 1)
        springs = (self.w, self.h, self.mood, self.seen, *self.look)
        for spring in springs:
            spring.step(dt)
        if self.content and self.fade < 1 and self.w.near(self.px(26)) and self.h.near(self.px(14)):
            self.fade = min(1.0, self.fade + dt * 7)
            self.content.attributes("-alpha", self.fade)

        blink = 0.0
        if now > self.next_blink:
            t = (now - self.next_blink) / .18
            blink = math.sin(math.pi * min(t, 1))
            if t >= 1:
                self.next_blink = now + random.uniform(2.5, 6)
        lively = self.kind != "rest"
        mic = bool(self.mic and self.mic.running)
        hearing = round(self.mic.segmenter.level, 1) if mic and self.mic.hearing else 0
        frame = (round(self.w.value, 1), round(self.h.value, 1), round(self.mood.value, 2),
                 round(self.seen.value, 2), round(blink, 1), self.x,
                 mic, hearing, *(round(v.value, 1) for v in self.look), now if lively else 0)
        if frame != self.last_frame:
            self.last_frame = frame
            self.paint(self.render(now if lively else 0, blink, mic, hearing), self.seen.value)
        moving = any(s.speed for s in springs) or blink or (self.content and self.fade < 1)
        self.root.after(8 if moving else 25 if lively else 80, self.tick)

    def render(self, t, blink, mic=False, hearing=0.0):
        w, h = max(self.w.value, self.px(40)), max(self.h.value, self.px(40))
        x0, y0, _, _ = self.body_box(w, h)
        pulse = .5 + .5 * math.sin(t * 3.2) if t else 0
        glow = .22 + (.3 * pulse if self.kind == "status" else .14 if t else 0)
        if self.kind == "listening":
            glow = .25 + .6 * hearing  # swells with the voice
        mood = min(max(self.mood.value, 0), 1)
        image = Image.new("RGBA", (self.W, self.H), (0, 0, 0, 0))
        body = draw_body(w, h, self.margin, glow, mood, self.s)
        image.paste(body, (int(x0) - self.margin, int(y0) - self.margin))
        size = self.px(40)
        lx = x0 + min(w / 2, self.px(36))
        ly = y0 + min(h / 2, self.px(38)) + (math.sin(t * 2.6) * self.px(2) if t else 0)
        logo = draw_logo(size, t * (7 if self.kind == "status" else 3), blink,
                         (self.look[0].value, self.look[1].value), mood)
        image.alpha_composite(logo, (int(lx - size / 2), int(ly - size / 2)))
        if mic:  # the microphone is on
            dot = self.px(8)
            lamp = Image.new("RGBA", (dot * 4, dot * 4), (0, 0, 0, 0))
            pen = ImageDraw.Draw(lamp)
            pen.ellipse((0, 0, dot * 4 - 1, dot * 4 - 1), fill=BODY)
            edge = dot * 4 // 6
            pen.ellipse((edge, edge, dot * 4 - edge, dot * 4 - edge), fill=(96, 240, 160))
            image.alpha_composite(lamp.resize((dot, dot), Image.LANCZOS),
                                  (int(lx + size * .3), int(ly + size * .28)))
        return image

    def _make_surface(self):
        screen = user32.GetDC(None)
        self.dc = gdi32.CreateCompatibleDC(screen)
        user32.ReleaseDC(None, screen)
        head = BITMAPINFOHEADER(biSize=ctypes.sizeof(BITMAPINFOHEADER), biWidth=self.W,
                                biHeight=-self.H, biPlanes=1, biBitCount=32)
        self.bits = ctypes.c_void_p()
        self.bitmap = gdi32.CreateDIBSection(self.dc, ctypes.byref(head), 0,
                                             ctypes.byref(self.bits), None, 0)
        gdi32.SelectObject(self.dc, self.bitmap)

    def paint(self, image, opacity):
        data = image.convert("RGBa").tobytes("raw", "BGRa")
        ctypes.memmove(self.bits, data, len(data))
        blend = BLENDFUNCTION(0, 0, int(255 * min(max(opacity, 0), 1)), 1)
        if not user32.UpdateLayeredWindow(self.hwnd, None, None,
                                          ctypes.byref(wintypes.SIZE(self.W, self.H)), self.dc,
                                          ctypes.byref(wintypes.POINT(0, 0)), 0,
                                          ctypes.byref(blend), 2):
            raise ctypes.WinError(ctypes.get_last_error())
