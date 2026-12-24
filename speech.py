"""
speech.py - Ghost's own voice. The words are spoken by the voice built into the computer; nothing is sent anywhere.
"""

import io
import re
import threading
import time
import wave

import system

# Opening the microphone restarts the sound system, which must not happen in the middle of a word.
SOUND = threading.Lock()
ECHO = 0.6  # seconds after speaking in which the microphone may still hear it


def aloud(text, most=700):
    """The text as it should be said: no web addresses or symbols read out."""
    text = re.sub(r"https?://(?:www\.)?([^/\s]+)\S*", r"\1", text)
    text = re.sub(r"[*_#`|<>~]+", " ", text)
    text = " ".join(text.split())
    if len(text) > most:
        cut = text.rfind(". ", 0, most)
        text = text[:cut + 1 if cut > most // 2 else most] + " The rest is on the screen."
    return text


class Speaker:
    def __init__(self, voice=lambda: ()):
        self.voice = voice  # gives what synthesize() needs besides the text
        self.stop = threading.Event()
        self.talking = 0  # sentences being prepared or spoken
        self.ended = 0.0
        self.lock = threading.Lock()

    @property
    def speaking(self):
        """Could the microphone be hearing Ghost itself?"""
        return self.talking > 0 or time.monotonic() - self.ended < ECHO

    def say(self, text, then=None, most=700):
        """Speak without waiting, instead of anything being said now. `then(finished)` follows on that thread.
        Up to `most` characters; reading a page out loud on request can be longer."""
        self.quiet()
        stop = self.stop = threading.Event()
        with self.lock:
            self.talking += 1
        threading.Thread(target=self._run, args=(aloud(text, most), stop, then), daemon=True).start()

    def quiet(self):
        self.stop.set()

    def _run(self, text, stop, then):
        try:
            if re.search(r"\w", text):
                self._play(system.synthesize(text, *self.voice()), stop)
        except Exception as e:  # no voice or no speakers: the words are on the screen as well
            print("Could not speak:", e)
        finally:
            with self.lock:
                self.talking -= 1
                self.ended = time.monotonic()
        if then:
            then(not stop.is_set())

    @staticmethod
    def _play(sound, stop):
        import sounddevice as sd
        with wave.open(io.BytesIO(sound)) as source:
            rate, channels = source.getframerate(), source.getnchannels()
            kind = {1: "uint8", 2: "int16", 4: "int32"}[source.getsampwidth()]
            with SOUND, sd.RawOutputStream(samplerate=rate, channels=channels, dtype=kind) as out:
                while not stop.is_set():
                    piece = source.readframes(rate // 20)
                    if not piece:
                        return  # leaving the block waits for the last piece
                    out.write(piece)
                out.abort()
