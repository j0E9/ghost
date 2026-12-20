"""
Ghost - an invisible AI assistant that lives on your Windows desktop.

No app window, no interface: Ghost sits in the background, listens for what you
ask, sees your screen, and acts on it. Its first skill is drawing on the screen.

Press Ctrl+Alt+A, type (or press Win+H and SAY) something like:
    "draw a cat in the middle"
    "circle the close button"
    "draw an arrow pointing at the search bar and write 'click here'"
Press Enter. Claude looks at your screen and draws the answer on top of it,
stroke by stroke. Your drawings stay click-through, so you can keep working.

Hotkeys:
  Ctrl+Alt+A   ask the AI to draw something
  Ctrl+Alt+D   draw yourself with the mouse (from screen_draw.py)
  Ctrl+Alt+Z   undo last drawing      Ctrl+Alt+C   clear all
  Ctrl+Alt+Q   quit

Needs: pip install anthropic pillow, plus Claude API credentials
(`ant auth login`, or set ANTHROPIC_API_KEY).
"""

import base64
import io
import json
import math
import sys
import threading
import tkinter as tk

from screen_draw import ScreenDraw

MODEL = "claude-opus-5-5"

SYSTEM = """You draw on top of the user's computer screen. You receive a screenshot \
and a request, and you answer with drawing instructions that are painted over the \
screen as a transparent overlay.

Coordinates are absolute pixels in the screenshot you were given (origin top-left). \
Use the screenshot to place things: if the user mentions something on screen \
("circle the button", "point at the logo"), find it and draw around/at it. If they \
just ask for a picture ("draw a cat"), draw it at a sensible spot and size \
(by default centred, about a third of the screen height) unless they say where.

Each item is either:
- kind "line": a pen stroke through `points` given as a flat list [x1, y1, x2, y2, ...]. \
Use enough points for smooth curves (a circle needs ~24-40 points; close shapes by \
repeating the first point). `text` is "".
- kind "text": a label at the first point in `points` ([x, y], the text centre); \
`width` is the font size in px.

Use clear bright colours (hex like "#ff3b30") and pen widths around 3-8. Draw like a \
confident illustrator: outlines first, then details. Keep it under ~60 items. \
`message` is a very short note to the user about what you drew."""

SCHEMA = {
    "type": "object",
    "properties": {
        "message": {"type": "string"},
        "items": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "kind": {"type": "string", "enum": ["line", "text"]},
                    "color": {"type": "string"},
                    "width": {"type": "number"},
                    "points": {"type": "array", "items": {"type": "number"}},
                    "text": {"type": "string"},
                },
                "required": ["kind", "color", "width", "points", "text"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["message", "items"],
    "additionalProperties": False,
}


def resized_size(width, height, max_edge=2576, max_tokens=4784):
    """Size Claude processes an image at (Claude 4.7+ tier), so coordinates line up."""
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


def ask_claude(request, png_bytes, img_w, img_h):
    """Returns (message, items) with coordinates in the screenshot's pixel space."""
    import anthropic

    client = anthropic.Anthropic()
    response = client.beta.messages.create(
        model=MODEL,
        max_tokens=16000,
        system=SYSTEM,
        output_config={
            "effort": "medium",
            "format": {"type": "json_schema", "schema": SCHEMA},
        },
        # If Claude Opus 5.5 declines, let the API retry on a fallback model.
        betas=["server-side-fallback-2026-07-01"],
        fallbacks="default",
        messages=[{
            "role": "user",
            "content": [
                {"type": "image", "source": {
                    "type": "base64", "media_type": "image/png",
                    "data": base64.standard_b64encode(png_bytes).decode()}},
                {"type": "text", "text":
                    f"Screenshot is {img_w}x{img_h} px.\nRequest: {request}"},
            ],
        }],
    )
    if response.stop_reason == "refusal":
        return "Claude declined to draw that.", []
    if response.stop_reason == "max_tokens":
        return "That drawing was too big - try something simpler.", []
    text = next(b.text for b in response.content if b.type == "text")
    data = json.loads(text)
    return data.get("message", ""), data.get("items", [])


class Ghost(ScreenDraw):
    def __init__(self):
        super().__init__()
        self.busy = False
        self.anim_queue = []
        self.anim_tag = None
        self.prompt_win = None
        self.flash("Ghost is ready - press Ctrl+Alt+A and tell me what you need", 4000)

    # ---- prompt box ----
    def on_command(self, cmd, arg):
        if cmd == "ask":
            self.open_prompt()

    def open_prompt(self):
        if self.busy:
            self.flash("Still drawing the last one...")
            return
        if self.prompt_win:
            self.prompt_win.destroy()
        win = tk.Toplevel(self.root)
        win.overrideredirect(True)
        win.attributes("-topmost", True)
        win.configure(bg="#222222", highlightbackground="#32ade6", highlightthickness=2)
        W, H = 640, 92
        win.geometry(f"{W}x{H}+{self.x0 + (self.w - W) // 2}+{self.y0 + self.h - H - 120}")
        tk.Label(win, text="What can I do?   (Win+H to speak  ·  Enter to send  ·  Esc to cancel)",
                 bg="#222222", fg="#bbbbbb", font=("Segoe UI", 9)).pack(anchor="w", padx=12, pady=(10, 4))
        entry = tk.Entry(win, font=("Segoe UI", 14), bg="#111111", fg="white",
                         insertbackground="white", relief="flat")
        entry.pack(fill="x", padx=12, ipady=6)
        entry.bind("<Return>", lambda e: self.submit(entry.get()))
        entry.bind("<Escape>", lambda e: self.close_prompt())
        self.prompt_win = win
        win.after(50, lambda: (win.focus_force(), entry.focus_set()))

    def close_prompt(self):
        if self.prompt_win:
            self.prompt_win.destroy()
            self.prompt_win = None

    def submit(self, text):
        text = text.strip()
        self.close_prompt()
        if not text:
            return
        self.busy = True
        # Let the prompt box vanish before taking the screenshot.
        self.root.after(200, lambda: self.capture_and_ask(text))

    def capture_and_ask(self, text):
        from PIL import ImageGrab
        self.surface.delete("flash")
        self.root.update()
        shot = ImageGrab.grab(all_screens=True)
        sw, sh = shot.size
        rw, rh = resized_size(sw, sh)
        if (rw, rh) != (sw, sh):
            shot = shot.resize((rw, rh))
        buf = io.BytesIO()
        shot.save(buf, "PNG")
        sx, sy = self.w / rw, self.h / rh   # screenshot px -> overlay px
        self.show_thinking(text)

        def work():
            try:
                msg, items = ask_claude(text, buf.getvalue(), rw, rh)
                self.root.after(0, lambda: self.start_drawing(msg, items, sx, sy))
            except Exception as e:
                err = f"{type(e).__name__}: {e}"
                if "auth" in err.lower() or "api_key" in err.lower() or "credentials" in err.lower():
                    err = "No Claude API sign-in: run `ant auth login` or set ANTHROPIC_API_KEY"
                self.root.after(0, lambda: self.fail(err[:110]))
        threading.Thread(target=work, daemon=True).start()

    def show_thinking(self, text):
        self.surface.delete("thinking")
        cx = self.w // 2
        self.surface.create_rectangle(cx - 260, self.h - 70, cx + 260, self.h - 36,
                                      fill="#222222", outline="#32ade6", tags="thinking")
        self.surface.create_text(cx, self.h - 53, fill="#eeeeee", font=("Segoe UI", 10),
                                 text=f"Thinking about: {text[:60]}", tags="thinking")

    def fail(self, err):
        self.busy = False
        self.surface.delete("thinking")
        self.flash(err, 6000)

    # ---- animated rendering ----
    def start_drawing(self, msg, items, sx=1.0, sy=1.0):
        self.surface.delete("thinking")
        self.stroke_n += 1
        tag = f"ai{self.stroke_n}"
        self.anim_tag = tag
        self.anim_queue = []
        for it in items:
            pts = it.get("points") or []
            xy = [(pts[i] * sx, pts[i + 1] * sy) for i in range(0, len(pts) - 1, 2)]
            if not xy:
                continue
            color = it.get("color") or "#ff3b30"
            width = max(1.0, float(it.get("width") or 4))
            if it.get("kind") == "text":
                self.anim_queue.append(("text", xy[0], color, width * min(sx, sy), it.get("text", "")))
            else:
                if len(xy) == 1:
                    xy.append(xy[0])
                for a, b in zip(xy, xy[1:]):
                    self.anim_queue.append(("seg", a, b, color, width))
        self.strokes.append(tag)  # one undo removes the whole AI drawing
        if msg:
            self.flash(msg, 3500)
        self.animate()

    def animate(self):
        for _ in range(6):  # segments per frame -> drawing speed
            if not self.anim_queue:
                self.busy = False
                return
            job = self.anim_queue.pop(0)
            if job[0] == "seg":
                _, a, b, color, width = job
                self.surface.create_line(*a, *b, fill=color, width=width,
                                         capstyle="round", joinstyle="round", tags=self.anim_tag)
            else:
                _, p, color, size, text = job
                self.surface.create_text(*p, text=text, fill=color, tags=self.anim_tag,
                                         font=("Segoe UI", max(8, int(size)), "bold"))
        self.root.after(12, self.animate)


DEMO = [
    {"kind": "line", "color": "#ffcc00", "width": 6,
     "points": sum(([500 + 150 * math.cos(t / 20 * math.tau), 400 + 150 * math.sin(t / 20 * math.tau)]
                    for t in range(21)), [])},
    {"kind": "line", "color": "#ffffff", "width": 8, "points": [450, 360, 452, 362]},
    {"kind": "line", "color": "#ffffff", "width": 8, "points": [550, 360, 552, 362]},
    {"kind": "line", "color": "#ff3b30", "width": 5,
     "points": sum(([500 + 80 * math.cos(t / 10 * math.pi), 420 + 60 * math.sin(t / 10 * math.pi)]
                    for t in range(11)), [])},
    {"kind": "text", "color": "#32ade6", "width": 28, "points": [500, 600], "text": "hello!"},
]

if __name__ == "__main__":
    app = Ghost()
    if "--demo" in sys.argv:  # draws a sample without calling the API
        app.root.after(500, lambda: app.start_drawing("demo smiley", DEMO))
    app.run()
