"""
watcher.py - "watch with me": while it is on, Ghost keeps a small picture of the screen every few
seconds, so that "what just happened?" can be answered from the last minute and a half, not only
from the moment the question is asked.

Off unless the user asks for it. The pictures stay in memory, are never saved, and are sent to
Claude only with a request. Watching ends by itself after a few hours.
"""

import base64
import io
import threading
import time
from collections import deque

EVERY = 3  # seconds between pictures
KEEP = 90  # seconds of pictures kept
WIDTH = 768  # small: enough to follow a scene and read subtitles
LONGEST = 3 * 60 * 60


class Watcher:
    def __init__(self, area, grab):
        """`area()` gives the (left, top, right, bottom) to watch; `grab(bbox)` gives a PIL image."""
        self.area, self.grab = area, grab
        self.frames = deque(maxlen=KEEP // EVERY)  # (time.monotonic(), JPEG bytes)
        self.lock = threading.Lock()
        self.stop = threading.Event()
        self.thread = None
        self.until = 0.0

    @property
    def on(self):
        return bool(self.thread and self.thread.is_alive() and not self.stop.is_set())

    def start(self):
        self.until = time.monotonic() + LONGEST
        if self.on:
            return "I'm already watching with you"
        self.stop = threading.Event()
        self.thread = threading.Thread(target=self._run, args=(self.stop,), daemon=True)
        self.thread.start()
        return ('Watching with you. Ask "what just happened?" any time, and say "stop watching" '
                "when you're done. Nothing is saved")

    def end(self):
        was = self.on
        self.stop.set()
        with self.lock:
            self.frames.clear()
        return "Stopped watching, and forgot what I saw" if was else "I wasn't watching"

    def _run(self, stop):
        while not stop.is_set() and time.monotonic() < self.until:
            started = time.monotonic()
            try:
                self.keep(self.grab(self.area()), stop=stop)
            except Exception:  # a locked screen or a monitor that just went away: try again later
                pass
            stop.wait(max(0.1, EVERY - (time.monotonic() - started)))
        if not stop.is_set():
            self.end()

    def keep(self, image, when=None, stop=None):
        """Keep a picture, unless the watching it belongs to has ended in the meantime."""
        from PIL import Image
        if image.width > WIDTH:
            image = image.resize((WIDTH, max(1, image.height * WIDTH // image.width)), Image.BILINEAR)
        buf = io.BytesIO()
        image.convert("RGB").save(buf, "JPEG", quality=70)
        with self.lock:  # end() sets `stop` before it clears, under this lock
            if stop is None or not stop.is_set():
                self.frames.append((time.monotonic() if when is None else when, buf.getvalue()))

    def recent(self, now=None):
        """[(seconds ago, image block for Claude), ...], oldest first. Empty when not watching."""
        now = time.monotonic() if now is None else now
        with self.lock:
            kept = [(when, data) for when, data in self.frames if now - when <= KEEP]
        return [(round(now - when), {"type": "image", "source": {
            "type": "base64", "media_type": "image/jpeg", "data": base64.standard_b64encode(data).decode()}})
            for when, data in kept]
