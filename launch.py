"""
launch.py - where the packaged app starts (see Ghost.spec). From source, start ghost.py instead.

    Ghost                    the app
    Ghost --check FILE       tries every part of the package, writes the result to FILE and ends
"""

import os
import sys


def settle_in():
    """Undo what packaging does to the programs Ghost starts, such as your apps and commands."""
    for name in ("stdout", "stderr"):  # there is no console to write to
        if getattr(sys, name) is None:
            setattr(sys, name, open(os.devnull, "w", encoding="utf-8"))
    if not getattr(sys, "frozen", False):
        return
    if sys.platform == "win32":
        import ctypes
        ctypes.windll.kernel32.SetDllDirectoryW(None)
        # Held until Ghost ends: tells the installer that it is running (AppMutex in installers/windows.iss).
        ctypes.windll.kernel32.CreateMutexW(None, False, "GhostAssistantRunning")
    elif sys.platform.startswith("linux"):  # or they would load Ghost's libraries instead of their own
        before = os.environ.pop("LD_LIBRARY_PATH_ORIG", None)
        os.environ.pop("LD_LIBRARY_PATH", None)
        if before:
            os.environ["LD_LIBRARY_PATH"] = before


def check(target):
    """Does everything that is easily left out of a package work? No microphone, no sound, no requests."""
    import tempfile
    import time
    import traceback
    results = []

    def try_out(name, work):
        try:
            results.append(f"ok    {name}: {work()}")
        except Exception:
            results.append(f"FAIL  {name}\n{traceback.format_exc()}")

    os.environ["GHOST_SETTINGS"] = os.path.join(tempfile.mkdtemp(), "settings.json")

    def claude():
        import settings
        return type(settings.client("not-a-key")).__name__

    def store():
        import keyring
        return type(keyring.get_keyring()).__module__

    def read():
        from PIL import Image, ImageDraw, ImageFont
        import reader
        picture = Image.new("RGB", (700, 160), "white")
        ImageDraw.Draw(picture).text((40, 40), "Hello Ghost", "black", ImageFont.load_default(64))
        text = " ".join(line.text for line in reader.read(picture))
        assert "ghost" in text.lower(), text
        return text

    def voice():
        import system
        sound = system.synthesize("Hello")
        assert sound[:4] == b"RIFF"
        return f"{len(sound)} bytes, {len(system.voices())} voices"

    def ears():
        import ctranslate2
        import numpy as np
        import sounddevice
        from faster_whisper import WhisperModel  # noqa: F401
        from faster_whisper.vad import get_speech_timestamps
        assert get_speech_timestamps(np.zeros(16000, "float32")) == []
        return f"ctranslate2 {ctranslate2.__version__}, {sounddevice.get_portaudio_version()[1]}"

    def design():
        import model3d
        part = model3d.Part({"name": "box", "shape": "box", "size": [1, 1, 1], "position": [0, 0, 0], "color": "#ff8800"})
        return f"{len(part.faces)} faces"

    def command():
        import shell
        out = shell.run("echo 'it works'", 30, lambda: None)
        assert "it works" in out, out
        return "it works"

    def window():
        import ghost
        ghost.Listener.start = lambda self: None
        ghost.Ghost.welcome = lambda self: None
        app = ghost.Ghost()

        def wait(seconds):
            end = time.time() + seconds
            while time.time() < end:
                app.root.update()
                time.sleep(0.005)
        wait(1)
        app.open_settings()
        wait(1.5)
        kind = app.dock.kind
        app.quit()
        assert kind == "settings", kind
        return "the dock and the settings open"

    for name, work in (("Claude", claude), ("Password store", store), ("Reading text", read), ("Speaking", voice),
                       ("Listening", ears), ("3D", design), ("Commands", command), ("Window", window)):
        try_out(name, work)
    with open(target, "w", encoding="utf-8") as f:
        f.write("\n".join(results) + "\n")
    return any(r.startswith("FAIL") for r in results)


if __name__ == "__main__":
    settle_in()
    if "--check" in sys.argv:
        failed = check(sys.argv[sys.argv.index("--check") + 1])
        sys.stdout.flush()
        os._exit(int(failed))  # whatever a library may still be doing in the background
    import ghost
    ghost.main()
