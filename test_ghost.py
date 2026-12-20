"""Checks Ghost's agent loop and safety rules. No API calls, no real mouse or keyboard.

Run: .\\.venv\\Scripts\\python.exe -m unittest
"""

import threading
import unittest
from types import SimpleNamespace as NS
from unittest import mock

import agent
import commands
import control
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
        for target, value in {
            "_send": lambda *i: self.sent.extend(i),
            "monitors": lambda: [(1, 0, 0, 1920, 1080), (2, 1920, 0, 3840, 2160)],
            "window_exe": lambda hwnd: self.exe,
        }.items():
            p = mock.patch.object(control, target, value)
            p.start()
            self.addCleanup(p.stop)
        for target in ("SetCursorPos", "ClipCursor"):
            p = mock.patch.object(control.user32, target, mock.Mock(return_value=1))
            setattr(self, target, p.start())
            self.addCleanup(p.stop)
        p = mock.patch.object(Desktop, "_grab", lambda *a: {"type": "image"})
        p.start()
        self.addCleanup(p.stop)
        self.exe = "notepad.exe"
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
        self.assertEqual(len(self.sent), 2 + 4)

    def test_failure_halts_the_rest_of_the_batch(self):
        self.run_agent([call("left_click", {"coordinate": [9999, 5]}), call("type", {"text": "no"})], "ok")
        bad, skipped = self.results()
        self.assertTrue(bad["is_error"])
        self.assertEqual(skipped["content"], agent.HALTED)
        self.assertEqual(self.sent, [])

    def test_sensitive_window_needs_approval_once(self):
        self.exe = "powershell.exe"
        self.ui.approve.return_value = True
        self.run_agent([call("type", {"text": "a"}), call("type", {"text": "b"})], "ok")
        self.ui.approve.assert_called_once()
        self.assertEqual(len(self.sent), 4)

    def test_no_means_no(self):
        self.exe = "powershell.exe"
        self.ui.approve.return_value = False
        self.run_agent([call("type", {"text": "a"}), call("key", {"text": "Return"})], "ok")
        self.assertEqual(self.sent, [])
        self.assertIn("said no", self.results()[0]["content"])

    def test_risky_shortcuts_ask_every_time(self):
        self.ui.approve.return_value = True
        self.run_agent([call("key", {"text": "shift+Delete"}), call("key", {"text": "super+r"}),
                        call("key", {"text": "shift+Delete"})], "ok")
        self.assertEqual(self.ui.approve.call_count, 3)

    def test_denied_permission_blocks_later_actions(self):
        self.ui.approve.return_value = False
        self.run_agent([call("ask_permission", {"question": "Send?"}, False), call("key", {"text": "Return"})], "ok")
        self.assertEqual(self.sent, [])

    def test_stop_ends_the_run_and_releases_the_mouse(self):
        self.ui.status.side_effect = lambda t: self.stop.set() if t == "Typing" else None
        with self.assertRaises(Stopped):
            self.run_agent([call("left_mouse_down"), call("type", {"text": "x"})], "ok")
        self.assertEqual([i.mi.dwFlags for i in self.sent], [0x2, 0x4])

    def test_stop_mid_sentence_and_keys_released(self):
        with self.assertRaises(Stopped), control.Held([0x10]):
            self.stop.set()
            self.desktop._type("hello")
        self.assertEqual(len(self.sent), 2)
        self.assertTrue(self.sent[1].ki.dwFlags & control.KEYUP)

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
        with mock.patch.object(control, "grab", lambda bbox: bbox), \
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
        self.assertEqual(control.parse_keys("ctrl+shift+Escape"), [0x11, 0x10, 0x1B])
        self.assertEqual(control.parse_keys("F5"), [0x74])
        self.assertIn(0x11, control.parse_keys("ctrl++"))
        for bad in ("ctrl+alt+x", "nonsense"):
            with self.assertRaises(ValueError):
                control.parse_keys(bad)

    def test_open_only_takes_known_apps_and_web_addresses(self):
        apps = {"Notepad": "n", "Word": "w", "WordPad": "p"}
        self.assertEqual(control.find_app("notepad", apps), "Notepad")
        self.assertEqual(control.find_app("word", apps), "Word")
        with mock.patch.object(control, "installed_apps", lambda: apps), \
                mock.patch.object(control.subprocess, "Popen") as popen, \
                mock.patch.object(control.webbrowser, "open") as web:
            for bad in ("cmd /c del x", "C:\\x.exe", "file:///C:/x", "javascript:1"):
                with self.assertRaises(ValueError):
                    control.open_target(bad)
            popen.assert_not_called()
            web.assert_not_called()

    # -- built-in commands --
    def run_command(self, text):
        with mock.patch.object(commands, "front_window", lambda: 1):
            return commands.run(commands.parse(text), self.desktop, self.ui)

    def test_command_types_without_claude(self):
        self.assertEqual(self.run_command("type hi"), "Typed")
        self.assertEqual(len(self.sent), 4)

    def test_command_asks_before_a_sensitive_window(self):
        self.exe = "powershell.exe"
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
            ("press the down arrow key twice", "key", ("down", 2)),
            ("press tab 3 times", "key", ("tab", 3)),
            ("copy that", "key", ("ctrl+c", 1)),
            ("scroll to the bottom", "key", ("ctrl+end", 1)),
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
        ]:
            with self.subTest(text=text):
                self.assertEqual(commands.parse(text)[:2], (name, arg))

    def test_everything_else_goes_to_claude(self):
        for text in ["open Notepad and write a shopping list", "what is on my screen?", "draw a cat",
                     "type a poem about rain", "type hello and press enter", "type hi in Notepad",
                     "press the save button", "press control alt X", "scroll down and tell me what this says",
                     "copy the phone number on this page", "close all my windows and shut down",
                     "open the file I saved yesterday in Word", "close the door", "play some jazz",
                     "what time is it in Tokyo?", "don't open Notepad", "", "type"]:
            with self.subTest(text=text):
                self.assertIsNone(commands.parse(text))

    def test_spoken_full_stop_is_not_typed(self):
        self.assertEqual(commands.parse("Type hello there.", spoken=True).arg, "hello there")
        self.assertEqual(commands.parse("Type hello there.").arg, "hello there.")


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
