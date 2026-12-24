"""
voice.py - Ghost's ears: always listening for its name ("Hey Ghost", "Ghost, ...", "..., Ghost").

Everything here runs on this PC. Sound is kept in memory only until it has been
turned into text, nothing is saved, and text without the wake phrase is dropped.

The speech model (Whisper small, 484 MB) is downloaded once, from the settings or with:
    .\\.venv\\Scripts\\python.exe voice.py --download
"""

import queue
import re
import sys
import threading
from collections import deque

import speech

MODEL = "Systran/faster-whisper-small"
LANGUAGE = "en"
RATE, BLOCK = 16000, 512  # 32 ms per block



def download():
    """Fetch the speech model, unless it is here already."""
    from faster_whisper.utils import download_model
    return download_model(MODEL)


def downloaded():
    from faster_whisper.utils import download_model
    try:
        download_model(MODEL, local_files_only=True)
        return True
    except Exception:
        return False


GREETING = r"(?:hey|hay|hi|hello|ok|okay|yo|oi|listen|excuse me|sorry)"
# The ways Whisper tends to mishear "Ghost".
HEARD_AS = {"ghost": ("ghost", "ghosts", "gost", "goast", "ghosty")}
WAKE = END = None


def set_name(name="Ghost"):
    """Ghost answers to its name, said the way people call someone: "Hey Ghost, ...", "Ghost, ...",
    "OK Ghost", or "..., Ghost." at the end. A name of the user's own choosing works too."""
    global WAKE, END
    words = [w for w in re.findall(r"[\w']+", name.lower()) if w] or ["ghost"]
    forms = HEARD_AS.get(" ".join(words), (r"\s+".join(map(re.escape, words)),))
    called = r"\b(?:" + "|".join(forms) + r")\b"
    WAKE = re.compile(rf"\b{GREETING}\b[\s,.!-]*{called}[\s,.!?:;-]*"  # "hey Ghost" anywhere
                      rf"|^\W*{called}(?:[,.!?:;]+\s*|\s*$)", re.I)  # "Ghost, ..." at the start
    END = re.compile(rf",\s*{called}\W*$", re.I)  # "open Notepad, Ghost."


set_name()
SLEEP = re.compile(r"(?:(?:ok(?:ay)?|thanks?|thank you|cheers)[\s,.!]*)?(?:that'?s (?:all|it|everything)(?: for now)?|go to sleep"
                   r"|(?:good)?bye|see you|i'?m done|we'?re done|nothing(?: else)?|never ?mind|no,? thanks?|you can sleep"
                   r"|(?:ok(?:ay)?|thanks?|thank you|cheers)(?: ghost)?)", re.I)
STOP = re.compile(r"\b(?:stop|cancel|abort)\b", re.I)
YES = re.compile(r"^\W*(?:yes|yeah|yep|yup|correct|perfect|that's it|that is it|looks (?:good|great|right)|export it)\b", re.I)
NO = re.compile(r"^\W*(?:no|nope|don'?t|do not)\b", re.I)


def interpret(text, state):
    """What an utterance means to Ghost: ("ask", request), ("wake", ""), ("stop", ""),
    ("no", ""), ("sleep", "") when the user is done for now, or None. `state` is idle, awake, busy, asking (an approval), confirming (a design)
    or speaking (the microphone may be hearing Ghost itself). Confirming a design also gives
    ("yes", "") and ("change", what to change)."""
    text = text.strip()
    found = None
    for found in WAKE.finditer(text):
        pass  # the last one counts: "... hey Ghost, no wait, hey Ghost, open Word"
    said = text[found.end():].strip() if found else text
    if not found and (end := END.search(text)):
        found, said = end, text[:end.start()].strip()
    short = len(re.findall(r"[\w']+", said)) <= 4
    if state == "confirming":  # nothing can go wrong here, so a spoken yes is fine
        if short and STOP.search(said):
            return "stop", ""
        if short and YES.match(said):
            return "yes", ""
        if short and NO.fullmatch(said.strip(" .,!?")):
            return "no", ""
        return ("change", said) if len(re.findall(r"[\w']+", said)) >= 2 else None
    if state == "speaking":
        return ("stop", "") if short and STOP.search(said) else None
    if state in ("busy", "asking"):
        # Stopping needs no wake phrase: stopping by mistake is harmless.
        if short and STOP.search(said):
            return "stop", ""
        # Only "no" works by voice. A "yes" could come from a video or someone else.
        if state == "asking" and short and NO.match(said):
            return "no", ""
        return None
    if not found and state != "awake":
        return None
    if not re.search(r"\w", said):
        return ("wake", "") if found else None
    if short and STOP.fullmatch(said.strip(" .,!?")):
        return "stop", ""
    if state == "awake" and SLEEP.fullmatch(said.strip(" .,!?")):
        return "sleep", ""
    return "ask", said


class Segmenter:
    """Cuts the microphone stream into utterances by loudness, adapting to the room."""

    LEAD, PAUSE, SHORTEST, LONGEST = 12, 24, 10, 625  # in blocks: 0.4 s, 0.8 s, 0.3 s, 20 s

    def __init__(self):
        self.floor = 0.003
        self.lead = deque(maxlen=self.LEAD)
        self.blocks = []
        self.loud = self.quiet = 0
        self.level = 0.0

    @property
    def active(self):
        return bool(self.blocks)

    def feed(self, block):
        """Add one block; returns a finished utterance, or None."""
        import numpy as np
        rms = float(np.sqrt(np.mean(block ** 2)))
        threshold = max(0.006, self.floor * 2.5)
        speaking = rms > threshold
        # Follow a quieter room quickly, a louder one (fan, music) slowly.
        self.floor += (rms - self.floor) * (0.002 if speaking else 0.05)
        self.level += (min(rms / 0.08, 1.0) - self.level) * 0.35
        if not self.blocks:
            self.lead.append(block)
            self.loud = self.loud + 1 if speaking else 0
            if self.loud >= 3:
                self.blocks, self.quiet = list(self.lead), 0
                self.lead.clear()
            return None
        self.blocks.append(block)
        self.quiet = 0 if speaking else self.quiet + 1
        if self.quiet < self.PAUSE and len(self.blocks) < self.LONGEST:
            return None
        blocks, self.blocks, self.loud = self.blocks, [], 0
        if len(blocks) - self.quiet < self.SHORTEST:
            return None
        return np.concatenate(blocks)


class Transcriber:
    def __init__(self):
        from faster_whisper import WhisperModel
        from faster_whisper.vad import get_speech_timestamps
        self.find_speech = get_speech_timestamps
        # Never downloads on its own; that is what --download is for.
        self.model = WhisperModel(MODEL, device="cpu", compute_type="int8", cpu_threads=4,
                                  local_files_only=True)

    def __call__(self, audio):
        if not self.find_speech(audio):
            return ""  # music, typing, a door: not worth the CPU
        segments, _ = self.model.transcribe(
            audio, language=LANGUAGE, beam_size=3, condition_on_previous_text=False,
            without_timestamps=True, hotwords="Hey Ghost")
        return " ".join(s.text.strip() for s in segments if s.no_speech_prob < 0.7)


class Listener:
    """Runs on its own thread. Calls on_text(text, echo) for each utterance and
    on_state(kind, message) with "on", "off" or "error". `speaking()` says whether Ghost is talking;
    `echo` is then true, because the words may be its own."""

    def __init__(self, on_text, on_state, speaking=lambda: False):
        self.speaking = speaking
        self.on_text, self.on_state = on_text, on_state
        self.segmenter = Segmenter()
        self.working = False  # turning speech into text right now
        self.stop = threading.Event()
        self.thread = None

    @property
    def running(self):
        return self.thread is not None and not self.stop.is_set()

    @property
    def hearing(self):
        return self.running and (self.segmenter.active or self.working)

    def start(self):
        self.stop = threading.Event()
        self.thread = threading.Thread(target=self.run, args=(self.stop, self.thread), daemon=True)
        self.thread.start()

    def close(self):
        self.stop.set()

    def run(self, stop, previous):
        if previous:  # switched off and on again quickly: let the old one close the microphone
            previous.join()
        try:
            transcribe = self.transcriber()
        except ImportError:
            return self.fail(stop, "Voice needs two more packages: run pip install -r requirements.txt")
        except Exception as e:
            missing = "LocalEntryNotFound" in type(e).__name__ or "snapshot" in str(e)
            return self.fail(stop, "To hear you I need a speech model. Right-click my logo and look under Voice" if missing
                             else f"Voice could not start: {e}"[:200])
        told = False
        while not stop.is_set():
            try:
                self.listen(transcribe, stop)
            except Exception as e:  # unplugged, or taken by another app: keep trying
                if not told and not stop.is_set():
                    told = True
                    self.on_state("error", f"I can't hear the microphone: {e}"[:200])
                stop.wait(5)

    def fail(self, stop, message):
        if not stop.is_set():
            stop.set()
            self.on_state("error", message)

    _shared = None

    def transcriber(self):
        if Listener._shared is None:  # loading takes seconds, so keep it across mutes
            Listener._shared = Transcriber()
        return Listener._shared

    def listen(self, transcribe, stop):
        import sounddevice as sd
        with speech.SOUND:
            sd._terminate()  # notice microphones plugged in since last time
            sd._initialize()
        self.segmenter = segmenter = Segmenter()
        sound = queue.Queue()
        with sd.InputStream(samplerate=RATE, blocksize=BLOCK, channels=1, dtype="float32",
                            callback=lambda data, *_: sound.put(data[:, 0].copy())):
            self.on_state("on", "")
            echo = False
            while not stop.is_set():
                try:
                    block = sound.get(timeout=3)
                except queue.Empty:
                    raise OSError("no sound is arriving")
                utterance = segmenter.feed(block)
                echo = self.speaking() or echo and (segmenter.active or utterance is not None)
                if utterance is None:
                    continue
                self.working = True
                try:
                    text = transcribe(utterance)
                finally:
                    self.working = False
                if text and not stop.is_set():
                    self.on_text(text, echo)


if __name__ == "__main__":
    if "--download" in sys.argv:
        print("Downloading Whisper small (484 MB) from huggingface.co ...")
        print("Ready:", download())
    else:
        print(__doc__)
