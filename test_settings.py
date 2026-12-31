"""Checks the settings: the file, the API key and what they change. No API calls, and never the real settings or key."""

import json
import os
import queue
import tempfile
import unittest
from types import SimpleNamespace as NS
from unittest import mock

import anthropic
import httpx2
import keyring
from keyring.backend import KeyringBackend

import agent
import commands
import ghost
import settings
import system
from test_ghost import FakeClient


class Memory(KeyringBackend):
    priority = 1

    def __init__(self):
        self.kept = {}

    def get_password(self, service, name):
        return self.kept.get((service, name))

    def set_password(self, service, name, value):
        self.kept[service, name] = value

    def delete_password(self, service, name):
        del self.kept[service, name]


class Safe(Memory):
    pass


Safe.__module__ = "keyring.backends.test"  # looks like one of the password stores keyring brings along


class SettingsTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.file = os.path.join(folder.name, "new", "settings.json")
        clean = {k: v for k, v in os.environ.items() if not k.startswith("ANTHROPIC_")}
        clean.update(GHOST_SETTINGS=self.file, ANTHROPIC_CONFIG_DIR=folder.name)
        self.store = Safe()
        for patch in (mock.patch.dict(os.environ, clean, clear=True),
                      mock.patch.object(keyring, "get_keyring", lambda: self.store)):
            patch.start()
            self.addCleanup(patch.stop)
        settings.load()
        self.addCleanup(settings._values.update, settings.DEFAULTS)

    def test_saved_and_read_again(self):
        self.assertEqual(settings._values, settings.DEFAULTS)
        settings.change("model", "claude-haiku-5-5")
        settings.change("mic", False)
        settings._values.clear()
        settings.load()
        self.assertEqual((settings.get("model"), settings.get("mic"), settings.get("steps")), ("claude-haiku-5-5", False, 40))
        self.assertEqual(os.listdir(os.path.dirname(self.file)), ["settings.json"])
        settings.reset()
        settings.load()
        self.assertEqual(settings._values, settings.DEFAULTS)

    def test_wrong_values(self):
        for name, value in (("model", "gpt"), ("steps", 100000), ("steps", "40"), ("mic", 1), ("nonsense", 1)):
            with self.subTest(name=name), self.assertRaises(ValueError):
                settings.change(name, value)
        os.makedirs(os.path.dirname(self.file))
        for text in ("", "{", "[]", '{"model": "gpt", "steps": [], "mic": null, "x": 1, "speed": 1.3}'):
            with open(self.file, "w") as f:
                f.write(text)
            settings.load()
            self.assertEqual({**settings._values, "speed": 1.0}, settings.DEFAULTS)
        self.assertEqual(settings.get("speed"), 1.3)  # the good one in the last file

    def test_usual_values_are_choices(self):
        for name, value in settings.DEFAULTS.items():
            self.assertTrue(settings._fits(name, value), name)

    def test_key_never_reaches_the_file(self):
        self.assertIsNone(settings.sign_in())
        settings.save_key("sk-ant-test")
        settings.change("talk", "always")
        with open(self.file) as f:
            self.assertNotIn("sk-ant", f.read())
        self.assertEqual((settings.sign_in(), settings.client().api_key), ("key", "sk-ant-test"))
        with mock.patch.dict(os.environ, ANTHROPIC_API_KEY="other"):  # the one entered in Ghost counts
            self.assertEqual(settings.client().api_key, "sk-ant-test")
            settings.remove_key()
            self.assertEqual((settings.sign_in(), settings.client().api_key), ("elsewhere", "other"))
        self.assertIsNone(settings.key())

    def test_no_store_that_keeps_plain_text(self):
        self.store = Memory()  # from somewhere else than keyring itself
        with self.assertRaisesRegex(OSError, "no password store"):
            settings.save_key("sk-ant-test")
        self.assertEqual(self.store.kept, {})
        with mock.patch("builtins.print"):
            self.assertIsNone(settings.key())

    @unittest.skipUnless(system.OS == "Windows", "other systems may ask the user to unlock their password store")
    def test_the_real_store(self):
        from keyring.backends.Windows import WinVaultKeyring
        self.store = WinVaultKeyring()
        with mock.patch.object(settings, "SERVICE", f"Ghost test {os.getpid()}"):
            settings.save_key("not a real key")
            try:
                self.assertEqual(settings.key(), "not a real key")
            finally:
                settings.remove_key()
            self.assertIsNone(settings.key())

    def test_checking_a_key(self):
        request = httpx2.Request("GET", "https://example.com")
        status = lambda kind, code: kind("no", response=httpx2.Response(code, request=request), body=None)
        for problem, fine, words in (
                (None, True, "works"), (status(anthropic.AuthenticationError, 401), False, "didn't accept"),
                (status(anthropic.PermissionDeniedError, 403), False, "didn't accept"),
                (anthropic.APIConnectionError(request=request), True, "couldn't reach"),
                (status(anthropic.InternalServerError, 500), True, "error 500"),
                (UnicodeEncodeError("ascii", "\u2022", 0, 1, "no"), False, "doesn't look like")):
            with self.subTest(problem=problem), \
                    mock.patch.object(settings, "client", lambda *a, **k: NS(models=NS(list=mock.Mock(side_effect=problem)))):
                result = settings.check_key("x")
                self.assertEqual(result[0], fine)
                self.assertIn(words, result[1])

    def test_requests_follow_the_settings(self):
        for model, falls_back in (("claude-opus-5-6", True), ("claude-haiku-5-5", False)):
            settings.change("model", model)
            settings.change("effort", "low")
            client, sent = FakeClient("Done"), []
            create = client.create
            client.beta.messages.create = lambda **k: (sent.append(k), create(**k))[1]
            desktop = mock.Mock(screenshot=lambda: {"type": "text", "text": "picture"})
            agent.Agent(client, desktop, mock.Mock()).run("hello")
            self.assertEqual((sent[0]["model"], sent[0]["output_config"]), (model, {"effort": "low"}))
            self.assertEqual("fallbacks" in sent[0], falls_back)

    def test_phrases(self):
        for text in ("settings", "Ghost settings", "open your settings", "change my API key", "add an api key"):
            self.assertEqual(commands.parse(text)[0], "settings", text)
        self.assertEqual(commands.parse("open settings")[:2], ("open", "settings"))  # the computer's own

    def test_no_key_tells_where_it_goes(self):
        for problem in (TypeError("Could not resolve authentication method"), ):
            self.assertEqual(ghost.explain(problem), ghost.NO_SIGN_IN)

    def test_voices(self):
        found = system.voices()
        self.assertTrue(all(len(v) == 2 and all(v) for v in found), found)
        if found:
            slow, fast = (len(system.synthesize("Hello there, how are you?", found[-1][0], speed)) for speed in (0.8, 1.3))
            self.assertGreater(slow, fast)
        try:
            self.assertEqual(system.synthesize("Hello", "a voice that was removed")[:4], b"RIFF")
        except OSError as e:
            self.skipTest(str(e))

    def test_forgetting(self):
        app = NS(past=[(float("inf"), "a", "b")])
        self.assertEqual(ghost.Ghost.earlier(app), [("a", "b")])
        settings.change("remember", False)
        self.assertEqual((ghost.Ghost.earlier(app), app.past), ([], []))

    def test_speech_model(self):
        app = mock.Mock(downloading=False, task=None, q=queue.Queue(), ears=mock.Mock(running=False))
        app.dock.kind = "rest"
        app.speech_arrived = lambda problem: ghost.Ghost.speech_arrived(app, problem)
        for result, listens in ((OSError("offline"), 0), (None, 1)):
            with mock.patch.object(ghost, "download", mock.Mock(side_effect=result)) as fetch:
                ghost.Ghost.download_speech(app)
                ghost.Ghost.download_speech(app)  # a second click changes nothing
                app.q.get(timeout=5)[1]()
                fetch.assert_called_once()
            self.assertEqual((app.ears.start.call_count, app.downloading), (listens, False))

    def test_other_settings_leave_the_microphone_alone(self):
        ears = mock.Mock(running=False)  # turned off with the shortcut
        app = NS(ears=ears, talk=None, devices=mock.Mock())
        ghost.Ghost.use_settings(app, ["model"])
        ears.start.assert_not_called()
        settings.change("talk", "never")
        ghost.Ghost.use_settings(app)
        self.assertIs(app.talk, False)
        ears.start.assert_called_once()


if __name__ == "__main__":
    unittest.main()
