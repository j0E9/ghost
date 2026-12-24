"""Checks Ghost's agent loop and safety rules. No API calls, no real mouse or keyboard.

Run: .\\.venv\\Scripts\\python.exe -m unittest
"""

import io
import json
import threading
import unittest
from types import SimpleNamespace as NS
from unittest import mock

import agent
import commands
import control
import system
import files
import notes
import pictures
import routines
import secure
import tempfile
import timers
import watcher
import os
from control import Desktop, Stopped
from voice import Segmenter, interpret


def call(name, args=None, computer=True):
    return NS(type="tool_use", id=f"id_{name}", name=name, input=args or {},
              toolset_name="computer" if computer else None)


class FakeClient:
    def __init__(self, *turns):
        self.turns, self.requests = list(turns), []
        self.beta = NS(messages=NS(create=self.create))

    def create(self, **kw):
        self.requests.append(list(kw["messages"]))
        turn = self.turns.pop(0)
        if isinstance(turn, str):
            return NS(stop_reason="end_turn", content=[NS(type="text", text=turn)])
        return NS(stop_reason="tool_use", content=turn)


class GhostTest(unittest.TestCase):
    def setUp(self):
        self.sent = []
        shifted = '~!@#$%^&*()_+{}|:"<>?'
        for target, value in {
            "key": lambda name, down: self.sent.append((name, down)),
            "char": lambda c: self.sent.append((c, "typed")),
            "button": lambda name, down, clicks=1: self.sent.append((name, down)),
            "wheel": lambda direction: self.sent.append((direction, "wheel")),
            "media": lambda action: self.sent.append((action, "media")),
            "set_cursor": lambda x, y: None,
            "cursor": lambda: (5, 5),
            "pin": lambda x, y: None,
            "unpin": lambda: None,
            "foreground": lambda: 1,
            "window_at": lambda x, y: 1,
            "window_pid": lambda window: 0,
            "needs_shift": lambda c: c in shifted if " " < c <= "~" else None,
            "monitors": lambda: [(1, 0, 0, 1920, 1080), (2, 1920, 0, 3840, 2160)],
            "window_exe": lambda window: self.exe,
        }.items():
            p = mock.patch.object(system, target, value)
            p.start()
            self.addCleanup(p.stop)
        p = mock.patch.object(Desktop, "_grab", lambda *a: {"type": "image"})
        p.start()
        self.addCleanup(p.stop)
        self.exe = "notepad"
        self.stop = threading.Event()
        self.desktop = Desktop(self.stop)
        self.ui = mock.Mock()

    def run_agent(self, *turns):
        self.client = FakeClient(*turns)
        return agent.Agent(self.client, self.desktop, self.ui).run("do it")

    def results(self, turn=1):
        return self.client.requests[turn][-1]["content"]

    def test_batch_runs_in_order_and_gets_a_screenshot(self):
        note = self.run_agent([call("left_click", {"coordinate": [10, 20]}), call("type", {"text": "hi"})], "Done.")
        self.assertEqual(note, "Done.")
        first, last = self.results()
        self.assertEqual(first["toolset_name"], "computer")
        self.assertEqual(last["content"][-1]["type"], "image")
        self.assertEqual(self.sent, [("left", True), ("left", False), ("h", "typed"), ("i", "typed")])

    def test_failure_halts_the_rest_of_the_batch(self):
        self.run_agent([call("left_click", {"coordinate": [9999, 5]}), call("type", {"text": "no"})], "ok")
        bad, skipped = self.results()
        self.assertTrue(bad["is_error"])
        self.assertEqual(skipped["content"], agent.HALTED)
        self.assertEqual(self.sent, [])

    def test_sensitive_window_needs_approval_once(self):
        self.exe = min(system.SENSITIVE)
        self.ui.approve.return_value = True
        self.run_agent([call("type", {"text": "a"}), call("type", {"text": "b"})], "ok")
        self.ui.approve.assert_called_once()
        self.assertEqual(len(self.sent), 2)

    def test_no_means_no(self):
        self.exe = min(system.SENSITIVE)
        self.ui.approve.return_value = False
        self.run_agent([call("type", {"text": "a"}), call("key", {"text": "Return"})], "ok")
        self.assertEqual(self.sent, [])
        self.assertIn("said no", self.results()[0]["content"])

    def test_risky_shortcuts_ask_every_time(self):
        risky = "cmd+BackSpace" if system.OS == "macOS" else "shift+Delete"
        self.ui.approve.return_value = True
        self.run_agent([call("key", {"text": keys}) for keys in (risky, risky, "Return", risky)], "ok")
        self.assertEqual(self.ui.approve.call_count, 3)

    def test_denied_permission_blocks_later_actions(self):
        self.ui.approve.return_value = False
        self.run_agent([call("ask_permission", {"question": "Send?"}, False), call("key", {"text": "Return"})], "ok")
        self.assertEqual(self.sent, [])

    def test_stop_ends_the_run_and_releases_the_mouse(self):
        self.ui.status.side_effect = lambda t: self.stop.set() if t == "Typing" else None
        with self.assertRaises(Stopped):
            self.run_agent([call("left_mouse_down"), call("type", {"text": "x"})], "ok")
        self.assertEqual(self.sent, [("left", True), ("left", False)])

    def test_stop_mid_sentence_and_keys_released(self):
        with self.assertRaises(Stopped), control.Held(["shift"]):
            self.stop.set()
            self.desktop._type("hello")
        self.assertEqual(self.sent, [("shift", True), ("shift", False)])

    def test_monitor_scaling(self):
        self.desktop.select_monitor(1)
        self.assertLessEqual(self.desktop.w, 1960)
        x, y = self.desktop.to_screen((self.desktop.w - 1, self.desktop.h - 1))
        self.assertTrue(5750 < x < 5760 and 2150 < y < 2160)
        with self.assertRaises(ValueError):
            self.desktop.select_monitor(2)

    def test_read_text_gives_clickable_positions(self):
        self.desktop.select_monitor(1)  # 3840x2160, shown to Claude at a smaller size
        lines = [control.reader.Line("Save", 1920, 1080)]
        with mock.patch.object(control, "grab", lambda bbox: mock.Mock(width=3840, height=2160)), \
                mock.patch.object(control.reader, "read", lambda image: lines):
            text = self.desktop.read_text([])
        x, y = map(int, text[1:text.index(")")].split(","))
        self.assertTrue(abs(x - self.desktop.w / 2) <= 1 and abs(y - self.desktop.h / 2) <= 1, text)
        self.assertTrue(text.endswith("Save"))
        with self.assertRaises(ValueError):
            self.desktop.read_text([50, 50, 50, 50])

    def test_reading_needs_no_new_screenshot_but_copies(self):
        with mock.patch.object(Desktop, "read_text", lambda self, region: "(1, 2) hi"):
            self.run_agent([call("read_text", {"region": []}, False), call("copy_text", {"text": "hi"}, False)], "ok")
        self.ui.copy.assert_called_once_with("hi")
        self.assertEqual([len(r["content"]) for r in self.results()], [1, 1])

    def test_looking_at_the_other_monitor_shows_it(self):
        with mock.patch.object(Desktop, "read_text", lambda self, region: f"on {self.monitor}"):
            self.run_agent([call("select_monitor", {"index": 1}, False),
                            call("read_text", {"region": []}, False)], "ok")
        self.assertEqual(self.results()[1]["content"][0]["text"], "on 1")
        self.assertEqual(self.results()[1]["content"][-1]["type"], "image")
        self.assertEqual(self.sent, [])

    def test_keys(self):
        self.assertEqual(control.parse_keys("ctrl+shift+Escape"), ["ctrl", "shift", "esc"])
        self.assertEqual(control.parse_keys("F5"), ["f5"])
        self.assertEqual(control.parse_keys("ctrl++"), ["ctrl", "shift", "+"])
        for bad in ("ctrl+alt+x", "nonsense"):
            with self.assertRaises(ValueError):
                control.parse_keys(bad)

    def test_open_only_takes_known_apps_and_web_addresses(self):
        apps = {"Notepad": "n", "Word": "w", "WordPad": "p"}
        self.assertEqual(control.find_app("notepad", apps), "Notepad")
        self.assertEqual(control.find_app("word", apps), "Word")
        with mock.patch.object(control, "installed_apps", lambda: apps), \
                mock.patch.object(system, "launch") as launch, \
                mock.patch.object(control.webbrowser, "open") as web:
            for bad in ("cmd /c del x", "C:\\x.exe", "file:///C:/x", "javascript:1"):
                with self.assertRaises(ValueError):
                    control.open_target(bad)
            launch.assert_not_called()
            web.assert_not_called()

    def test_screenshots_leave_out_the_dock(self):
        from PIL import Image
        with mock.patch.object(system, "grab", lambda bbox: Image.new("RGB", (200, 200), "red")), \
                mock.patch.object(control, "covered", lambda: (150, 150, 300, 300)):
            image = control.grab((100, 100, 200, 200))  # twice as many pixels as points
        self.assertEqual(image.getpixel((90, 90)), (255, 0, 0))
        self.assertEqual(image.getpixel((110, 110)), (128, 128, 128))

    def test_every_system_shortcut_is_valid(self):
        for keys in [*system.SHORTCUTS.values(), system.SWITCH, *commands.SHORTCUTS.values()]:
            with self.subTest(keys=keys):
                self.assertTrue(control.parse_keys(keys))

    # -- built-in commands --
    def run_command(self, text):
        with mock.patch.object(commands, "front_window", lambda: 1):
            return commands.run(commands.parse(text), self.desktop, self.ui)

    def test_command_types_without_claude(self):
        self.assertEqual(self.run_command("type hi"), "Typed")
        self.assertEqual(len(self.sent), 2)

    def test_command_asks_before_a_sensitive_window(self):
        self.exe = min(system.SENSITIVE)
        self.ui.approve.return_value = False
        for text in ("type hi", "press enter", "close this window"):
            with self.subTest(text=text), self.assertRaises(PermissionError):
                self.run_command(text)
        self.assertEqual(self.sent, [])

    def test_stop_halts_a_command(self):
        self.stop.set()
        with self.assertRaises(Stopped):
            self.run_command("volume up")
        self.assertEqual(self.sent, [])

    def test_open_needs_a_real_app_or_hands_over_to_claude(self):
        apps = {"Notepad": "n", "Git GUI": "g", "Google Chrome": "c"}
        with mock.patch.object(control, "installed_apps", lambda: apps), \
                mock.patch.object(control, "open_target", lambda t: t):
            self.assertEqual(self.run_command("open notepad"), "Notepad")
            self.assertEqual(self.run_command("open chrome"), "Google Chrome")
            self.assertEqual(self.run_command("open youtube"), "https://youtube.com")
            for text in ("open it", "open pod bay doors"):
                with self.subTest(text=text), self.assertRaises(commands.NotMine):
                    self.run_command(text)


class ParseTest(unittest.TestCase):
    def test_phrases(self):
        for text, name, arg in [
            ("Open Notepad.", "open", "Notepad"),
            ("please open the calculator app", "open", "calculator"),
            ("Can you open Notepad, please?", "open", "Notepad"),
            ("open YouTube dot com", "visit", "https://YouTube.com"),
            ("go to github.com/j0E9", "visit", "https://github.com/j0E9"),
            ("google best pizza & pasta", "visit", "https://www.google.com/search?q=best+pizza+%26+pasta"),
            ("Scroll down.", "scroll", ("down", 6)),
            ("scroll up a little", "scroll", ("up", 2)),
            ("scroll down three times", "scroll", ("down", 18)),
            ("Press Enter", "key", ("enter", 1)),
            ("press control shift T", "key", ("ctrl+shift+t", 1)),
            ("press Ctrl+S", "key", ("ctrl+s", 1)),
            ("press command S", "key", ("cmd+s", 1)),
            ("press the down arrow key twice", "key", ("down", 2)),
            ("press tab 3 times", "key", ("tab", 3)),
            ("copy that", "shortcut", "ctrl+c"),
            ("scroll to the bottom", "shortcut", "ctrl+end"),
            ("type Hello, World", "type", "Hello, World"),
            ('type "a poem"', "type", "a poem"),
            ("type exactly the end", "type", "the end"),
            ("close this window", "window", "close"),
            ("minimise the window", "window", "minimise"),
            ("Read my screen.", "read_screen", None),
            ("copy the text on my screen", "copy_screen", None),
            ("read this window", "read_window", None),
            ("take a screenshot", "screenshot", None),
            ("what time is it?", "time", None),
            ("what can you do?", "help", None),
            ("Calculate 15 plus 8.", "math", "23"),
            ("What's 7 times 6?", "math", "42"),
            ("Convert 2 miles to km, please", "math", "3.218688 km"),
        ]:
            with self.subTest(text=text):
                self.assertEqual(commands.parse(text)[:2], (name, arg))

    def test_everything_else_goes_to_claude(self):
        for text in ["open Notepad and write a shopping list", "what is on my screen?", "draw a cat",
                     "type a poem about rain", "type hello and press enter", "type hi in Notepad",
                     "press the save button", "press control alt X", "scroll down and tell me what this says",
                     "copy the phone number on this page", "close all my windows and shut down",
                     "open the file I saved yesterday in Word", "close the door", "play some jazz",
                     "what time is it in Tokyo?", "don't open Notepad", "", "type",
                     "calculate 2 plus 3 times 4", "convert 1 usd to eur", "what is 2 miles in kg"]:
            with self.subTest(text=text):
                self.assertIsNone(commands.parse(text))

    def test_math_is_quick_and_harmless(self):
        command = commands.parse("calculate 15 plus 8")
        self.assertTrue(command.quick)
        self.assertIn(command.name, commands.HARMLESS)
        self.assertEqual(commands.run(command, mock.Mock(), mock.Mock()), "23")

    def test_spoken_full_stop_is_not_typed(self):
        self.assertEqual(commands.parse("Type hello there.", spoken=True).arg, "hello there")
        self.assertEqual(commands.parse("Type hello there.").arg, "hello there.")


class TimerTest(unittest.TestCase):
    def tearDown(self):
        timers.cancel()

    def test_phrases(self):
        for text, arg in [
            ("Set a timer for 4 minutes.", ("add", (240, ""))),
            ("set a 3 minute timer for tea", ("add", (180, "tea"))),
            ("Remind me in 10 minutes to take the tea out", ("add", (600, "take the tea out"))),
            ("remind me to call mum in half an hour", ("add", (1800, "call mum"))),
            ("remind me inspect the tea in 4 minutes", ("add", (240, "inspect the tea"))),
            ("remind me in 5 minutes", ("add", (300, ""))),
            ("set a timer for two and a half minutes", ("add", (150, ""))),
            ("timer for an hour and a half", ("add", (5400, ""))),
            ("set a timer for 1 minute 30 seconds", ("add", (90, ""))),
            ("cancel my timers", ("cancel", None)),
            ("how long is left on the timer?", ("list", None)),
        ]:
            with self.subTest(text=text):
                command = commands.parse(text, spoken=True)
                self.assertEqual((command.name, command.arg, command.quick), ("timer", arg, True))
        self.assertIn("timer", commands.HARMLESS)
        for text in ["set a timer", "set a timer for 2 days", "remind me to buy milk tomorrow",
                     "remind me in 0 minutes to blink"]:
            with self.subTest(text=text):
                self.assertIsNone(commands.parse(text))

    def test_rings_once_with_the_label(self):
        rang = threading.Event()
        notes = []
        with mock.patch.object(timers, "on_ring", lambda note: (notes.append(note), rang.set())):
            self.assertEqual(timers.add(0.05, "take the tea out"), "I'll remind you in 1 second to take the tea out")
            self.assertTrue(rang.wait(2))
        self.assertEqual(notes, ["Reminder: Take the tea out"])
        self.assertEqual(timers.left(), "No timers are running")

    def test_cancelling_by_voice(self):
        # Idle, it is a request; busy or talking, "cancel" stops Ghost and leaves the timers alone.
        for text in ["Hey Ghost, cancel the timer.", "Hey Ghost, stop the timer"]:
            kind, request = interpret(text, "idle")
            self.assertEqual((kind, commands.parse(request, spoken=True).arg), ("ask", ("cancel", None)))
            self.assertEqual(interpret(text, "busy"), ("stop", ""))
        self.assertEqual(commands.parse(interpret("cancel my timers", "awake")[1], spoken=True).arg,
                         ("cancel", None))

    def test_list_and_cancel(self):
        with mock.patch.object(timers, "on_ring") as ring:
            commands.run(commands.parse("set a timer for 5 minutes"), mock.Mock(), mock.Mock())
            timers.add(90, "tea")
            self.assertEqual(timers.left(), "1 minute 30 seconds left (tea); 5 minutes left")
            self.assertEqual(commands.run(commands.parse("cancel the timers"), mock.Mock(), mock.Mock()),
                             "Cancelled 2 timers")
            self.assertEqual(timers.left(), "No timers are running")
        ring.assert_not_called()


class NotesAndRoutinesTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        for patch in (mock.patch.object(notes, "folder", folder.name),
                      mock.patch.object(routines, "file", os.path.join(folder.name, "routines.json")),
                      mock.patch.object(control, "open_target", return_value="Opened"),
                      mock.patch.object(commands, "open_app", return_value="Opened Notepad")):
            patch.start()
            self.addCleanup(patch.stop)
        self.ui, self.desktop = mock.Mock(), mock.Mock()

    def say(self, text):
        command = commands.parse(text, spoken=True)
        return command and commands.run(command, self.desktop, self.ui)

    def test_notes_and_lists(self):
        self.assertEqual(self.say("Take a note that the Plumber comes at 3."), "Added to your notes")
        self.assertEqual(self.say("Add Milk to my shopping list"), "Added Milk to your shopping list")
        self.say("put eggs on the shopping list")
        self.assertEqual(self.say("What's on my shopping list?"), "In your shopping list: Milk; eggs")
        self.assertEqual(self.say("read my notes"), "In your notes: the Plumber comes at 3")
        self.assertEqual(self.say("remove milk from my shopping list"), "Removed milk from your shopping list")
        self.assertEqual(self.say("remove tea from my shopping list"), "I couldn't find tea in your shopping list")
        self.ui.approve.return_value = False
        with self.assertRaises(PermissionError):
            self.say("clear my shopping list")
        self.ui.approve.return_value = True
        self.assertEqual(self.say("clear my shopping list"), "Cleared your shopping list")
        self.assertEqual(notes.items("shopping"), [])
        self.assertIsNone(commands.parse("put this on the list"))

    def test_routines(self):
        self.assertIn('when you say "good morning"', self.say(
            "When I say good morning, open Notepad, then flip a coin and then read my notes"))
        self.assertEqual(routines.steps("good morning"), ["open Notepad", "flip a coin", "read my notes"])
        self.assertTrue(self.say("Good morning!").startswith("Opened Notepad. "))
        self.assertIn("good morning", self.say("what are my routines"))
        self.assertIn("already means", self.say("when I say open Notepad, flip a coin"))
        self.assertIn("can't do", self.say("when I say tea time, set a timer for 4 minutes, then make me tea"))
        self.say("When I say greeting, type Hello World")
        self.say("when I say sign off, tell me the time, then type Best, Sam Jones")
        self.assertEqual(routines.steps("greeting"), ["type Hello World"])
        self.assertEqual(routines.steps("sign off"), ["tell me the time", "type Best, Sam Jones"])
        self.say("When I say hi, flip a coin, then type Hello, World")
        self.assertEqual(routines.steps("hi"), ["flip a coin", "type Hello, World"])
        self.assertEqual(notes.original("Hi, Bob and Ann", "hi bob and ann", 3, 14), "Bob and Ann")
        self.assertEqual(self.say("forget good morning"), 'Forgot "good morning"')
        self.assertIsNone(commands.parse("good morning"))

    def test_routine_never_hands_over_to_claude(self):
        self.say("When I say party, flip a coin, then play missing artist, then open Notepad")
        with mock.patch.object(commands.music, "run", return_value=None):
            note = self.say("party")
        self.assertRegex(note, r'^(Heads|Tails)\. I stopped at "play missing artist": ')
        commands.open_app.assert_not_called()  # the steps after it don't run

    def test_chance_and_battery(self):
        self.assertIn(self.say("flip a coin"), ("Heads", "Tails"))
        self.assertTrue(1 <= int(self.say("pick a number between 10 and 1")) <= 10)
        self.assertRegex(self.say("roll two dice"), r"^You rolled \d, \d: \d+$")
        with mock.patch.object(commands.psutil, "sensors_battery", return_value=None):
            self.assertEqual(self.say("how much battery is left?"), "This computer has no battery")
        battery = NS(percent=41.6, power_plugged=False, secsleft=5400)
        with mock.patch.object(commands.psutil, "sensors_battery", return_value=battery):
            self.assertEqual(self.say("what's my battery level"), "Battery at 42%, on battery, about 1 hour 30 minutes left")


class FindAndReadTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.home = os.path.realpath(folder.name)  # macOS /var is /private/var, Windows has short names
        os.mkdir(os.path.join(self.home, "Matrix extras.mkv"))  # a folder, never opened as a film
        for name in ("The.Matrix.1999.mkv", "matrix notes.txt", "Budget 2026.xlsx", "Paris beach.jpg"):
            with open(os.path.join(self.home, name), "w", encoding="utf-8") as f:
                f.write("Hello from the notes")
        for patch in (mock.patch.object(files, "HOME", self.home),
                      mock.patch.object(system, "user_folders", return_value={}),
                      mock.patch.object(system, "open_path")):
            self.opened = patch.start()
            self.addCleanup(patch.stop)
        self.ui, self.desktop = mock.Mock(), mock.Mock()

    def say(self, text):
        return commands.run(commands.parse(text, spoken=True), self.desktop, self.ui)

    def test_find_and_open(self):
        self.assertIn("Found 1: ", self.say("find the matrix movie"))
        self.assertIn("Budget 2026.xlsx", self.say("where is my budget file?"))
        self.assertIn("Paris beach.jpg", self.say("find my photos from Paris"))
        self.assertEqual(self.say("find my file called taxes"), "I couldn't find a file called taxes")
        self.assertTrue(self.say("open the movie The Matrix").startswith("Opened "))
        self.opened.assert_called_once_with(os.path.join(self.home, "The.Matrix.1999.mkv"))
        with self.assertRaises(commands.NotMine):  # Claude may find it online
            self.say("play the movie Inception")
        for text in ("open the file I saved yesterday in Word", "find my files", "find the cheapest flight"):
            self.assertIsNone(commands.parse(text), text)

    def test_read_out_loud(self):
        self.assertTrue(self.say("read the file matrix notes out loud").startswith("Reading "))
        self.ui.read_aloud.assert_called_once_with("Hello from the notes")
        self.assertEqual(commands.parse("read my screen out loud").name, "aloud_screen")
        self.assertEqual(commands.parse("read this to me").name, "aloud_window")


class MusicTest(unittest.TestCase):
    def test_music_is_wired_in(self):
        with mock.patch.object(commands.music, "parse", return_value="queen") as parse, \
                mock.patch.object(commands.music, "run", return_value="Playing 12 songs by Queen") as run:
            command = commands.parse("Play Queen.", spoken=True)
            self.assertEqual(command[:2], ("music", "queen"))
            self.assertIn("music", commands.HARMLESS)
            desktop = mock.Mock()
            self.assertEqual(commands.run(command, desktop, mock.Mock()), "Playing 12 songs by Queen")
            parse.assert_called_with("play queen")
            run.assert_called_once_with("queen", commands.KINDS["song"], desktop.check)
            run.return_value = None
            with self.assertRaises(commands.NotMine):  # Claude can find it online
                commands.run(command, desktop, mock.Mock())

    def test_other_requests_pass_by(self):
        with mock.patch.object(commands.music, "parse", return_value=None):
            self.assertEqual(commands.parse("play the song Bohemian Rhapsody").arg, ("open", "song", "bohemian rhapsody"))
            self.assertEqual(commands.parse("pause").name, "media")


class WatchTest(unittest.TestCase):
    def test_phrases(self):
        for text, on in [("Watch with me", True), ("watch this movie with me", True), ("start watching", True),
                         ("Stop watching.", False), ("you can stop watching the film", False)]:
            with self.subTest(text=text):
                self.assertEqual(commands.parse(text, spoken=True)[:3], ("watch", on, True))
        ui = mock.Mock()
        commands.run(commands.parse("watch with me"), mock.Mock(), ui)
        ui.watch.assert_called_once_with(True)

    def test_keeps_only_the_last_minute_and_a_half(self):
        from PIL import Image
        w = watcher.Watcher(lambda: (0, 0, 10, 10), None)
        for t in range(0, 200, 3):
            w.keep(Image.new("RGB", (1920, 1080)), when=t)
        frames = w.recent(now=200)
        self.assertEqual(len(frames), watcher.KEEP // watcher.EVERY)
        self.assertEqual([ago for ago, _ in frames], sorted((ago for ago, _ in frames), reverse=True))
        self.assertLessEqual(frames[0][0], watcher.KEEP)
        self.assertEqual(frames[-1][1]["source"]["media_type"], "image/jpeg")
        self.assertEqual(w.end(), "I wasn't watching")
        self.assertEqual(w.recent(), [])

    def test_a_late_picture_is_not_kept_after_stopping(self):
        from PIL import Image
        release, grabbing = threading.Event(), threading.Event()

        def slow_grab(box):
            grabbing.set()
            release.wait(2)
            return Image.new("RGB", (100, 50))
        w = watcher.Watcher(lambda: (0, 0, 10, 10), slow_grab)
        w.start()
        self.assertTrue(grabbing.wait(2))
        old = w.thread
        w.end()
        w.grab = lambda box: threading.Event().wait(5)  # watching again, with no new picture yet
        w.start()
        release.set()  # the picture taken before stopping arrives now
        old.join(2)
        self.assertEqual(w.recent(), [])
        w.end()

    def test_watching_runs_and_forgets(self):
        from PIL import Image
        grabbed = threading.Event()
        w = watcher.Watcher(lambda: (0, 0, 10, 10), lambda box: grabbed.set() or Image.new("RGB", (100, 50)))
        self.assertTrue(w.start().startswith("Watching with you"))
        self.assertTrue(grabbed.wait(2))
        self.assertTrue(w.on)
        for _ in range(100):  # the picture is kept a moment after it is taken
            if w.recent():
                break
            threading.Event().wait(0.02)
        self.assertEqual(len(w.recent()), 1)
        self.assertEqual(w.end(), "Stopped watching, and forgot what I saw")
        self.assertFalse(w.on)
        self.assertEqual(w.recent(), [])

    def test_only_questions_about_the_film_get_the_frames(self):
        import ghost
        for text in ("what just happened?", "explain this scene", "who is the man in the hat?", "I missed that"):
            self.assertTrue(ghost.WATCHING.search(text), text)
        for text in ("what's going on?", "why did she leave?", "recap the last minute", "who was that?"):
            self.assertTrue(ghost.WATCHING.search(text), text)
        for text in ("open Notepad and write a list", "turn on dark mode", "show me how to change my wallpaper",
                     "find a video about cooking", "just open my email", "what is the weather",
                     "who is the president of France", "make a movie poster"):
            self.assertFalse(ghost.WATCHING.search(text), text)


class NaturalWakeTest(unittest.TestCase):
    def tearDown(self):
        import voice
        voice.set_name()

    def test_called_by_name_in_many_ways(self):
        for text, expected in {
            "Ghost, open Notepad": ("ask", "open Notepad"), "OK Ghost what time is it": ("ask", "what time is it"),
            "Yo Ghost!": ("wake", ""), "Ghost?": ("wake", ""), "Open Notepad, Ghost.": ("ask", "Open Notepad"),
            "Excuse me Ghost, scroll down": ("ask", "scroll down"),
            "Ghost stories are scary": None, "I saw a ghost, honestly": None, "open notepad ghost": None,
        }.items():
            with self.subTest(text=text):
                self.assertEqual(interpret(text, "idle"), expected)

    def test_a_name_of_the_users_choosing(self):
        import voice
        voice.set_name("Jarvis")
        self.assertEqual(interpret("Jarvis, open Notepad", "idle"), ("ask", "open Notepad"))
        self.assertEqual(interpret("thanks, Jarvis", "idle"), ("ask", "thanks"))
        self.assertIsNone(interpret("Hey Ghost, open Notepad", "idle"))

    def test_done_for_now(self):
        for text in ("That's all.", "thanks, that's all", "Go to sleep", "Bye!", "never mind", "No thanks", "thank you"):
            self.assertEqual(interpret(text, "awake"), ("sleep", ""), text)
        self.assertEqual(interpret("open Word", "awake"), ("ask", "open Word"))
        self.assertIsNone(interpret("that's all", "idle"))

    def app(self):
        import ghost
        app = mock.Mock(turns=0, woken=0.0, awake_until=0.0, MOST_TURNS=15, LONGEST_AWAKE=900, task=None)
        app.ears.running = True
        for name in ("awake", "keep_awake", "called"):
            setattr(app, name, getattr(ghost.Ghost, name).__get__(app))
        return ghost, app

    def test_stays_awake_until_quiet(self):
        ghost, app = self.app()
        with mock.patch.object(ghost.settings, "get", return_value=60), mock.patch.object(ghost.time, "monotonic") as now:
            now.return_value = 100000.0  # a computer that has been on for a long time
            app.called()
            self.assertTrue(app.awake())
            now.return_value += 59
            self.assertTrue(app.awake())
            now.return_value += 2
            self.assertFalse(app.awake())  # a minute of quiet
            app.keep_awake()
            app.turns = 15
            self.assertFalse(app.awake())  # never for ever, whatever is heard
            app.turns, now.return_value = 0, 100000.0 + 901
            app.keep_awake()
            self.assertFalse(app.awake())

    def test_hey_ghost_with_a_request_starts_a_conversation(self):
        ghost, app = self.app()
        app.dock.kind = "rest"
        with mock.patch.object(ghost.settings, "get", return_value=60), \
                mock.patch.object(ghost.time, "monotonic", return_value=100000.0):
            ghost.Ghost.on_heard(app, "Hey Ghost, open Notepad")
            app.submit.assert_called_once_with("open Notepad", spoken=True)
            self.assertTrue(app.awake())
            ghost.Ghost.on_heard(app, "and scroll down")  # no name needed now
            app.submit.assert_called_with("and scroll down", spoken=True)
            self.assertEqual(app.turns, 1)

    def test_what_was_heard_is_always_shown(self):
        ghost, app = self.app()
        with mock.patch.object(ghost, "Task"), mock.patch.object(ghost.system, "cannot_control", return_value=None):
            ghost.Ghost.submit(app, "open Notepad", spoken=True)
        app.dock.show.assert_called_once()
        self.assertEqual(app.dock.show.call_args.args[0], "heard")
        app.prioritize.assert_called_once()

    def test_only_a_call_by_name_pushes_the_dock_forward(self):
        ghost, app = self.app()
        app.get_ready.return_value = True
        with mock.patch.object(ghost.settings, "get", return_value=60):
            ghost.Ghost.listen_now(app)
            app.prioritize.assert_called_once()
            ghost.Ghost.listen_now(app, "Anything else?", show=3)
            app.prioritize.assert_called_once()


class PicturesAndLinksTest(unittest.TestCase):
    def test_downloads_check_certificates_with_the_system(self):
        import ssl
        context = secure.context()
        self.assertIs(context, secure.context())
        self.assertEqual(context.verify_mode, ssl.CERT_REQUIRED)
        self.assertTrue(context.check_hostname)
        answer = mock.MagicMock()
        answer.__enter__.return_value.read.return_value = b"{}"
        with mock.patch.object(pictures.urllib.request, "urlopen", return_value=answer) as urlopen:
            pictures._get("https://commons.wikimedia.org/x")
        self.assertIs(urlopen.call_args.kwargs["context"], context)

    def test_phrases(self):
        for text, thing in [("What does a pangolin look like?", "pangolin"), ("show me pictures of the Eiffel Tower", "eiffel tower"),
                            ("find me a photo of a red panda", "red panda")]:
            self.assertEqual(commands.parse(text, spoken=True)[:2], ("pictures", thing), text)
        self.assertIsNone(pictures.parse("what does this look like"))  # the screen: for Claude
        self.assertEqual(commands.parse("show me pictures of my holiday").name, "find")  # files on this PC
        for text in ("find a video about cooking", "find me a video of cats", "play a song about love"):
            self.assertIsNone(commands.parse(text), text)  # Claude searches the web
        self.assertEqual(commands.parse("find my holiday video").arg, ("find", "video", "holiday"))

    def test_search_keeps_only_real_pictures(self):
        answer = {"query": {"pages": {
            "1": {"index": 2, "title": "File:Pangolin b.jpg", "imageinfo": [{"mime": "image/jpeg", "thumburl": "https://u/b",
                  "descriptionurl": "https://c/b", "extmetadata": {"Artist": {"value": "<a>Ann</a>"},
                                                                  "LicenseShortName": {"value": "CC BY 4.0"}}}]},
            "2": {"index": 1, "title": "File:Pangolin a.png", "imageinfo": [{"mime": "image/png", "thumburl": "https://u/a"}]},
            "3": {"index": 3, "title": "File:Clip.ogv", "imageinfo": [{"mime": "video/ogg", "thumburl": "https://u/c"}]}}}}

        def get(url, limit=0):
            return (json.dumps(answer).encode(), "application/json") if "api.php" in url else (b"img", "image/jpeg")
        with mock.patch.object(pictures, "_get", get):
            found = pictures.search("pangolin")
        self.assertEqual([p["title"] for p in found], ["Pangolin a", "Pangolin b"])
        self.assertEqual(found[1]["credit"], "Ann, CC BY 4.0")
        with mock.patch.object(pictures, "_get", return_value=(b'{"error": {}}', "")), \
                mock.patch.object(pictures.time, "sleep"):
            with self.assertRaises(RuntimeError):
                pictures.search("pangolin")
        with self.assertRaises(ValueError):
            pictures._get("http://example.com/x")

    def test_saving_never_overwrites(self):
        from PIL import Image
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        data = io.BytesIO()
        Image.new("RGB", (4, 4), "red").save(data, "PNG")
        picture = {"title": "Pangolin", "credit": "Ann, CC BY 4.0", "page": "https://c/b", "data": data.getvalue()}
        with mock.patch.object(pictures.system, "pictures_folder", return_value=folder.name):
            os.makedirs(os.path.join(folder.name, "Ghost"))
            leftover = os.path.join(folder.name, "Ghost", "pangolin 1 - credit.txt")
            with open(leftover, "w") as f:
                f.write("keep me")
            first, second = pictures.save(picture, "pangolin"), pictures.save(picture, "pangolin")
        self.assertEqual([os.path.basename(first), os.path.basename(second)], ["pangolin 2.jpg", "pangolin 3.jpg"])
        with open(leftover) as f:
            self.assertEqual(f.read(), "keep me")
        with open(second[:-4] + " - credit.txt", encoding="utf-8") as f:
            self.assertIn("CC BY 4.0", f.read())

    def test_cards_stay_until_closed(self):
        import ghost
        task = mock.Mock(card=False)
        task.desktop.check = lambda: None
        with mock.patch.object(ghost.pictures, "search", return_value=[{"data": b""}]):
            self.assertEqual(ghost.Task.show_pictures(task, "pangolin"), "Here's what pangolin looks like")
        self.assertTrue(task.card)
        task.post.assert_called_once()
        task = mock.Mock(card=False)
        note = ghost.Task.show_links(task, "Is it one of these?", [
            {"title": "A", "url": "https://youtube.com/watch?v=1"}, {"title": "B", "url": "javascript:alert(1)"},
            {"title": "C", "url": "file:///C:/x"}])
        self.assertEqual(note, "Showed 1 result")
        self.assertEqual(task.post.call_args.args[2], [{"title": "A", "url": "https://youtube.com/watch?v=1"}])
        with self.assertRaises(ValueError):
            ghost.Task.show_links(mock.Mock(), "x", [{"url": "ftp://x"}])
        task = mock.Mock(card=True)
        ghost.Task.status(task, "Thinking")
        task.post.assert_not_called()  # no status over an open card
        app = mock.Mock(task=mock.Mock(card=True, read_out=False, spoken=False, request="r"), past=[])
        ghost.Ghost.finish(app, "Here's what pangolin looks like")
        app.flash.assert_not_called()  # the gallery stays up


class VoiceTest(unittest.TestCase):
    def check(self, state, cases):
        for text, expected in cases.items():
            with self.subTest(state=state, text=text):
                self.assertEqual(interpret(text, state), expected)

    def test_idle_needs_the_wake_phrase(self):
        self.check("idle", {
            "Hey Ghost, open Notepad.": ("ask", "open Notepad."),
            "hey, ghost. what is this page about?": ("ask", "what is this page about?"),
            "So I said fine. Hey Ghost scroll down": ("ask", "scroll down"),
            "Hey Ghost open Word, hey Ghost open Excel": ("ask", "open Excel"),
            "Hey Ghost!": ("wake", ""),
            "Hey Ghost, stop.": ("stop", ""),
            "Open Notepad and delete everything": None,
            "That house has a ghost, they said": None,
            "Stop it": None,
            "": None,
        })

    def test_awake_takes_the_next_sentence(self):
        self.check("awake", {"open Notepad": ("ask", "open Notepad"), "...": None, "cancel": ("stop", "")})

    def test_busy_only_stops(self):
        self.check("busy", {"Stop!": ("stop", ""), "Hey Ghost, stop": ("stop", ""), "Hey Ghost open Word": None,
                            "the bus will stop near the old station today": None})

    def test_yes_never_works_by_voice(self):
        self.check("asking", {"Yes": None, "Yes, do it": None, "Hey Ghost, yes do it": None,
                              "No.": ("no", ""), "Don't": ("no", ""), "Stop": ("stop", "")})

    def test_segmenter_finds_one_utterance_in_noise(self):
        import numpy as np
        rng = np.random.default_rng(1)
        quiet = lambda s: rng.normal(0, .002, int(16000 * s)).astype("float32")
        sound = np.concatenate([quiet(2), rng.normal(0, .08, 16000).astype("float32"), quiet(2)])
        s = Segmenter()
        found = [u for i in range(0, len(sound) - 511, 512) if (u := s.feed(sound[i:i + 512])) is not None]
        self.assertEqual(len(found), 1)
        self.assertTrue(1.5 < len(found[0]) / 16000 < 2.6)


if __name__ == "__main__":
    unittest.main()
