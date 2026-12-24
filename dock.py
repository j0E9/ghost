"""
dock.py - Ghost's face: a small floating logo that stretches into whatever is
needed (type box, status, message, approval card) and shrinks back afterwards.

The glass body and the logo are painted with Pillow onto a per-pixel transparent
window, so edges are smooth. Text and inputs are ordinary Tk widgets in a second
window that fades in on top once the body has opened.
"""

import math
import os
import random
import time
import tkinter as tk

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageTk

import control
import system

BODY = "#14151c"
TEXT, DIM = "#f2f3f7", "#8b8fa3"
CALM = ((110, 240, 255), (124, 92, 255))   # cyan to violet
ASKING = ((255, 214, 102), (255, 122, 89))  # amber to coral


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
    font = system.font(10, bold=True)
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
def typing_now():
    """Sample activity only. No keyboard hooks, characters or key history."""
    try:
        if system.OS == "Windows":
            import ctypes
            # Recent input with a stationary pointer is usually typing or scrolling.
            # Ask for only the last input time, never individual key states.
            info = (ctypes.c_uint32 * 2)(8, 0)
            if ctypes.windll.user32.GetLastInputInfo(info):
                return ((ctypes.windll.kernel32.GetTickCount() - info[1]) & 0xffffffff) < 150
            return False
        if system.OS == "macOS":
            import Quartz
            return Quartz.CGEventSourceSecondsSinceLastEventType(
                Quartz.kCGEventSourceStateCombinedSessionState, Quartz.kCGEventKeyDown) < .25
        if system.OS == "Linux":
            from system import linux
            with linux._lock:
                return any(linux._x().query_keymap())
    except Exception:
        # Keyboard state may be unavailable on a restricted desktop.
        return False
    return False


class Dock:
    def __init__(self, root, on_click, monitor=0, on_menu=lambda: None):
        self.root, self.on_click = root, on_click
        self.s = system.scale()
        self.W, self.H, self.margin = self.px(720), self.px(460), self.px(26)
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
        self.last_check = self.last_input_check = -1.0
        self.pointer = None
        self.quiet_until = 0.0
        self.priority = self.blocked = False
        self.last_frame = None
        self.mic = None  # a voice.Listener while voice is on
        self.along = 0.5  # where the dock rests along the bottom edge, 0..1

        self.drag = None
        self.surface = system.Surface(root, self.W, self.H, self._press, self._drag, self._release,
                                      lambda e: on_menu())
        self.set_monitor(monitor)
        if not self.surface.hidden_from_capture:
            control.covered = self.covered
        self.tick()

    def px(self, v):
        return int(round(v * self.s))

    # -- position --
    def set_monitor(self, index):
        found = system.monitors()
        self.handle, self.left, self.top, self.mw, self.mh = found[min(index, len(found) - 1)]
        self.floor = system.work_bottom(self.handle)  # top of the taskbar
        self._place()

    def _place(self):
        half = self.rest_size / 2 + self.px(10)
        self.anchor = self.left + half + (self.mw - 2 * half) * self.along
        self.x = int(min(max(self.anchor - self.W / 2, self.left), self.left + self.mw - self.W))
        self.y = self.floor - self.H
        self.surface.place(self.x, self.y)

    def body_box(self, w, h):
        """The body inside the window, kept on screen however wide it gets."""
        edge = w / 2 + self.px(12)
        cx = min(max(self.anchor - self.x, edge), self.W - edge)
        bottom = self.H - self.px(16)
        return cx - w / 2, bottom - h, cx + w / 2, bottom

    def covered(self):
        """Where the dock is on the screen, for screenshots to blank out."""
        if not self.seen.value:
            return None
        x0, y0, x1, y1 = self.body_box(self.w.value, self.h.value)
        edge = self.px(4)
        return self.x + x0 - edge, self.y + y0 - edge, self.x + x1 + edge, self.y + y1 + edge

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
        self.priority = clickable or focus or asking
        self.last_check = -1.0
        self.mood.target = 1.0 if asking else 0.0
        self.seen.target = 1.0
        win = self.content = tk.Toplevel(self.root)
        system.float_window(win, focusable=focus)
        win.configure(bg=BODY)
        win.attributes("-topmost", True)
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
        win.update_idletasks()
        system.fade_window(win, 0.0)
        win.deiconify()
        system.style_window(win, through=not clickable, focusable=focus)
        # While Ghost works its own clicks must pass straight through the dock.
        self.surface.through(not clickable)
        self.fade = 0.0
        if ms:
            self.timer = self.root.after(ms, self.rest)

    def rest(self):
        """Shrink back to the logo."""
        self._cancel_timer()
        self._drop_content()
        self.priority = False
        self.last_check = -1.0
        self.kind = "rest"
        self.mood.target = 0.0
        self.w.target = self.h.target = self.rest_size
        self.surface.through(False)

    def lift(self):
        self.surface.lift()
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
    def important(self, kind):
        return self.priority or kind in ("question", "prompt", "settings", "reminder")

    def prioritize(self):
        """Keep just this panel visible until replaced or dismissed."""
        self.priority = True
        self.seen.target = 1.0

    def _obstructs(self, box):
        window = system.foreground()
        if not window or system.window_pid(window) == os.getpid() or system.is_desktop(window):
            return False
        if system.fills(window, self.left, self.top, self.mw, self.mh):
            return True
        if self.kind == "rest":
            return False
        # Conservatively protect the whole active window, including its text caret.
        l, t, r, b = system.window_rect(window)
        x0, y0, x1, y1 = box
        return max(l, x0) < min(r, x1) and max(t, y0) < min(b, y1)

    def _visible(self, now, mx, my):
        if self.important(self.kind):
            return True
        x0, y0, x1, y1 = self.body_box(self.w.target, self.h.target)
        box = self.x + x0, self.y + y0, self.x + x1, self.y + y1
        if now - self.last_check >= .3:
            self.last_check = now
            self.blocked = self._obstructs(box)
        if self.kind == "rest":
            return not self.blocked
        if self.blocked:
            return False
        pad = self.px(42)
        if box[0] - pad <= mx <= box[2] + pad and box[1] - pad <= my <= box[3] + pad:
            self.quiet_until = max(self.quiet_until, now + .65)
        if now - self.last_input_check >= .1:
            self.last_input_check = now
            stationary = self.pointer == (mx, my)
            self.pointer = (mx, my)
            if (system.OS != "Windows" or stationary) and typing_now():
                self.quiet_until = now + 1.5
        return now >= self.quiet_until

    def tick(self):
        now = time.perf_counter()
        dt, self.last = min(now - self.last, .04), now
        x0, y0, x1, y1 = self.body_box(self.w.value, self.h.value)
        mx, my = system.cursor()
        self.seen.target = float(self._visible(now, mx, my))
        self.surface.pump(self.x + x0 <= mx <= self.x + x1 and self.y + y0 <= my <= self.y + y1)
        dx, dy = mx - (self.x + x0 + self.px(30)), my - (self.y + (y0 + y1) / 2)
        far = max(math.hypot(dx, dy), self.px(120))
        self.look[0].target, self.look[1].target = round(dx / far, 1), round(dy / far, 1)
        springs = (self.w, self.h, self.mood, self.seen, *self.look)
        for spring in springs:
            spring.step(dt)
        if self.content and self.fade < 1 and self.w.near(self.px(26)) and self.h.near(self.px(14)):
            self.fade = min(1.0, self.fade + dt * 7)
        if self.content:
            system.fade_window(self.content, self.fade * max(0, min(1, self.seen.value)))

        blink = 0.0
        if now > self.next_blink:
            t = (now - self.next_blink) / .18
            blink = math.sin(math.pi * min(t, 1))
            if t >= 1:
                self.next_blink = now + random.uniform(2.5, 6)
        lively = self.kind != "rest" and self.seen.value > 0
        mic = bool(self.mic and self.mic.running)
        hearing = round(self.mic.segmenter.level, 1) if mic and self.mic.hearing else 0
        frame = (round(self.w.value, 1), round(self.h.value, 1), round(self.mood.value, 2),
                 round(self.seen.value, 2), round(blink, 1), self.x,
                 mic, hearing, *(round(v.value, 1) for v in self.look), now if lively else 0)
        if frame != self.last_frame:
            self.last_frame = frame
            self.surface.paint(self.render(now if lively else 0, blink, mic, hearing),
                               min(max(self.seen.value, 0), 1), (x0, y0, x1, y1))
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
