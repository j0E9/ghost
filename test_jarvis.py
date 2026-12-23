"""Checks speaking, pointing, 3D designs and devices. No API calls, no sound, no printing, no mouse or keyboard."""

import json
import os
import struct
import tempfile
import threading
import time
import unittest
from unittest import mock

import numpy as np

import agent
import commands
import control
import files
import ghost
import model3d
import speech
import system
from control import Stopped
from test_ghost import FakeClient, call
from voice import interpret

BOX = {"name": "box", "shape": "box", "size": [1, 2, 3], "position": [0, 0, 1.5], "color": "#ff8800"}


def volume(part):
    a, b, c = (part.points[part.faces[:, i]] for i in range(3))
    return np.einsum("ij,ij->", a, np.cross(b, c)) / 6


class ModelTest(unittest.TestCase):
    def test_every_shape_is_closed_and_the_right_way_out(self):
        for expected, spec in [
            (6, {}),
            (np.pi / 4, {"shape": "cylinder", "size": [1, 1, 1], "sides": 128}),
            (np.pi / 12, {"shape": "cylinder", "size": [1, 1, 1], "top": 0, "sides": 128}),
            (np.pi / 6, {"shape": "sphere", "size": [1, 1, 1], "sides": 128}),
            (2 * np.pi ** 2 * .4 * .01, {"shape": "torus", "size": [1, 1, .2], "sides": 128}),
            (np.pi, {"shape": "lathe", "outline": [0, 0, 1, 0, 1, 1, 0, 1], "sides": 128}),
            (np.pi, {"shape": "lathe", "outline": [0, 1, 1, 1, 1, 0, 0, 0], "sides": 128}),
            (1.5, {"shape": "extrude", "size": [1, 1, 2], "outline": [0, 0, 1, 0, 1, .5, .5, .5, .5, 1, 0, 1]}),
            (1.5, {"shape": "extrude", "size": [1, 1, 2], "outline": [0, 1, .5, 1, .5, .5, 1, .5, 1, 0, 0, 0]}),
        ]:
            with self.subTest(spec=spec):
                part = model3d.Part({**BOX, **spec, "rotation": [20, 30, 40]})
                self.assertAlmostEqual(volume(part), expected, delta=expected * .01)
                edges = {}
                _, same = np.unique(np.round(part.points, 9), axis=0, return_inverse=True)
                for a, b, c in same.reshape(-1)[part.faces]:
                    for edge in ((a, b), (b, c), (c, a)):
                        edges[edge] = edges.get(edge, 0) + 1
                self.assertTrue(all(edges.get((b, a)) == n for (a, b), n in edges.items()), "it has holes")

    def test_bad_designs_are_refused(self):
        for wrong in ({"shape": "blob"}, {"size": [1, 0, 1]}, {"size": [1, 1]}, {"size": [1, 1, float("nan")]}, {"color": "red"},
                      {"shape": "extrude"}, {"shape": "extrude", "outline": [0, 0, 1, 1, 1, 0, 0, 1]}, {"position": ["a", 0, 0]},
                      {"shape": "torus", "size": [1, 1, 1]}, {"shape": "lathe", "outline": [-1, 0, 1, 0, 1, 1]}, {"sides": 9999}):
            with self.subTest(wrong=wrong), self.assertRaises(ValueError):
                model3d.Design("x", [{**BOX, **wrong}])
        with self.assertRaises(ValueError):
            model3d.Design("x", [])

    def test_preview_shows_the_colour_and_what_is_in_front(self):
        behind = {**BOX, "name": "behind", "color": "#0000ff", "size": [1, 1, 1], "position": [0, 5, 1.5]}
        picture = model3d.Design("x", [{**BOX, "position": [0, 0, 1.5]}, behind]).view(0, 200, 120)
        self.assertEqual(picture.size, (200, 120))
        r, g, b = picture.getpixel((100, 60))
        self.assertTrue(r > g > b)
        self.assertEqual(picture.getpixel((2, 2)), (0x14, 0x15, 0x1c))

    def test_glb_is_a_valid_file(self):
        data = model3d.Design("x", [BOX, {**BOX, "name": "ball", "shape": "sphere"}]).glb()
        magic, version, length = struct.unpack("<4sII", data[:12])
        self.assertEqual((magic, version, length), (b"glTF", 2, len(data)))
        size = struct.unpack("<I", data[12:16])[0]
        head, blob = json.loads(data[20:20 + size]), data[28 + size:]
        self.assertEqual(head["buffers"][0]["byteLength"], len(blob))
        for mesh in head["meshes"]:
            p = mesh["primitives"][0]
            spot, index = (head["accessors"][i] for i in (p["attributes"]["POSITION"], p["indices"]))
            view = head["bufferViews"][index["bufferView"]]
            numbers = np.frombuffer(blob, "<u4", index["count"], view["byteOffset"])
            self.assertLess(numbers.max(), spot["count"])
        self.assertAlmostEqual(head["accessors"][0]["min"][1], 0)  # it stands on the ground, y up
        self.assertAlmostEqual(head["accessors"][0]["max"][1], 3)

    def test_export_makes_new_names_and_works_without_blender(self):
        design = model3d.Design("../My: chair?", [BOX])
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(system, "blender", lambda: None):
            names = [os.path.basename(design.export(folder, ["glb", "blend"], lambda: None)[0]) for _ in range(2)]
            self.assertEqual(names, ["My chair.glb", "My chair 2.glb"])
            with self.assertRaises(ValueError):
                design.export(folder, ["blend"], lambda: None)
            self.assertEqual(len(os.listdir(folder)), 2)

    @unittest.skipUnless(system.blender(), "Blender is not installed")
    def test_blend(self):
        with tempfile.TemporaryDirectory() as folder:
            path, = model3d.Design("x", [BOX]).export(folder, ["blend"], lambda: None)
            self.assertGreater(os.path.getsize(path), 1000)


class AgentTest(unittest.TestCase):
    def setUp(self):
        for target, name, value in ((control.Desktop, "_grab", lambda *a: {"type": "image"}),
                                    (system, "monitors", lambda: [(1, 0, 0, 1920, 1080), (2, 1920, 0, 1280, 720)]),
                                    (system, "work_bottom", lambda handle: 1040 if handle == 1 else 680),
                                    (system, "printers", lambda: [("Office", True), ("PDF", False)])):
            p = mock.patch.object(target, name, value)
            p.start()
            self.addCleanup(p.stop)
        self.desktop, self.ui = control.Desktop(threading.Event()), mock.Mock()
        self.ui.picture_size.return_value = 80, 50

    def run_agent(self, *turns):
        self.client = FakeClient(*turns)
        self.agent = agent.Agent(self.client, self.desktop, self.ui)
        self.agent.run("do it")
        return self.client.requests[-1][-1]["content"]

    def test_only_a_confirmed_design_is_exported(self):
        design, export = call("design_3d", {"title": "Box", "parts": [BOX]}, False), call("export_3d", {"formats": ["glb"]}, False)
        with tempfile.TemporaryDirectory() as folder, \
                mock.patch.object(system, "user_folders", lambda: {"Documents": folder}):
            for answer, words in ((False, "not it"), ("make it taller", "taller")):
                self.ui.confirm.return_value = answer
                result = self.run_agent([design, export], "ok")
                self.assertIn(words, result[0]["content"][0]["text"])
                self.assertTrue(result[1]["is_error"])
            self.assertEqual(os.listdir(folder), [])
            self.ui.confirm.return_value = True
            self.assertIn("Box.glb", self.run_agent([design, export], "ok")[1]["content"][0]["text"])
            self.assertEqual(os.listdir(os.path.join(folder, "Ghost designs")), ["Box.glb"])
            # A new design has to be confirmed again.
            self.ui.confirm.side_effect = [True, False]
            self.assertTrue(self.run_agent([design, design, export], "ok")[2]["is_error"])

    def test_the_last_design_comes_along_with_a_follow_up(self):
        client = FakeClient("ok")
        brain = agent.Agent(client, self.desktop, self.ui)
        brain.design = model3d.Design("Box", [BOX]), False
        brain.run("make it taller", [("build a box", "Okay")])
        self.assertIn('"title":"Box"', client.requests[0][0]["content"][0]["text"])

    def test_point_and_wait(self):
        self.ui.point.return_value = True
        result = self.run_agent([call("point", {"coordinate": [100, 50], "label": "Click here", "wait_for_click": True}, False)], "ok")
        self.assertIn("clicked", result[0]["content"][0]["text"])
        self.assertEqual(result[0]["content"][-1]["type"], "image")  # what the click did
        self.assertEqual(self.ui.point.call_args[0][2:], ("Click here", True))
        for bad in ({}, {"coordinate": [1]}, {"coordinate": [99999, 1]}):
            self.assertTrue(self.run_agent([call("point", bad, False)], "ok")[0]["is_error"])

    def test_printing_always_asks_and_names_the_printer(self):
        with tempfile.NamedTemporaryFile(suffix=".txt", delete=False) as f:
            pass
        self.addCleanup(os.remove, f.name)
        with mock.patch.object(system, "print_file") as sent:
            job = lambda printer, copies=1: [call("print_file", {"path": f.name, "printer": printer, "copies": copies}, False)]
            self.ui.approve.return_value = False
            self.assertTrue(self.run_agent(job(""), "ok")[0]["is_error"])
            self.ui.approve.return_value = True
            for wrong in (job("Nowhere"), job("", 500)):
                self.assertTrue(self.run_agent(wrong, "ok")[0]["is_error"])
            sent.assert_not_called()
            self.run_agent(job("", 2), "ok")
            self.assertEqual(sent.call_args[0][1:], ("Office", 2))
            self.assertIn("2 copies on Office", self.ui.approve.call_args[0][0])

    def test_window_goes_to_the_other_monitor_and_fits(self):
        with mock.patch.object(system, "windows", lambda: [(7, "Notes")]), mock.patch.object(system, "window_exe", lambda w: "n"), \
                mock.patch.object(system, "window_rect", lambda w: (100, 100, 1700, 500)), \
                mock.patch.object(system, "place_window") as place:
            self.run_agent([call("list_windows", {}, False), call("move_window", {"number": 0, "monitor": 1}, False)], "ok")
            place.assert_called_once_with(7, 1920, 140, 1280, 400)


class TalkTest(unittest.TestCase):
    def test_confirming_a_design_by_voice(self):
        for text, expected in (("Yes!", ("yes", "")), ("Looks good", ("yes", "")), ("No.", ("no", "")), ("Stop", ("stop", "")),
                               ("Make the legs longer", ("change", "Make the legs longer")),
                               ("No, make it red", ("change", "No, make it red")), ("Hmm", None)):
            with self.subTest(text=text):
                self.assertEqual(interpret(text, "confirming"), expected)

    def test_ghost_does_not_obey_itself(self):
        for text in ("Hey Ghost, open Notepad", "Yes", "No", "Looks good"):
            self.assertIsNone(interpret(text, "speaking"))
        self.assertEqual(interpret("Stop!", "speaking"), ("stop", ""))

    def test_what_is_read_out(self):
        self.assertEqual(speech.aloud("Go to https://www.example.com/a/b?c now **please**"), "Go to example.com now please")
        self.assertLess(len(speech.aloud("A sentence. " * 200)), 760)

    def test_speaker(self):
        speaker, played, done = speech.Speaker(), [], threading.Event()
        with mock.patch.object(system, "synthesize", lambda text: text), \
                mock.patch.object(speech.Speaker, "_play", staticmethod(lambda sound, stop: (played.append(sound), stop.wait(0.2)))):
            speaker.say("hello", lambda finished: played.append(finished) or done.set())
            self.assertTrue(speaker.speaking)
            self.assertTrue(done.wait(3))
            self.assertEqual(played, ["hello", True])
            self.assertTrue(speaker.speaking)  # the echo
            time.sleep(speech.ECHO + .1)
            self.assertFalse(speaker.speaking)
            done.clear()
            speaker.say("again", lambda finished: played.append(finished) or done.set())
            speaker.quiet()
            done.wait(3)
            self.assertEqual(played[-1], False)
        with mock.patch.object(system, "synthesize", mock.Mock(side_effect=OSError("no voice"))), mock.patch("builtins.print"):
            done.clear()
            speaker.say("x", lambda finished: done.set())
            self.assertTrue(done.wait(3))

    def test_voice_of_this_computer(self):
        try:
            sound = system.synthesize("Hello")
        except OSError as e:
            self.skipTest(str(e))
        self.assertEqual(sound[:4], b"RIFF")
        self.assertGreater(len(sound), 5000)

    def test_phrases(self):
        for text, name, arg in (("where is the save button?", "point", "save"), ("point at Downloads", "point", "downloads"),
                                ("where's the Edit menu on my screen", "point", "edit"), ("be quiet", "talk", False),
                                ("talk to me", "talk", True)):
            with self.subTest(text=text):
                self.assertEqual(commands.parse(text)[:2], (name, arg))
        for text in ("where is my invoice", "where is Paris"):
            self.assertIsNone(commands.parse(text))

    def test_pointing_at_words(self):
        desktop, ui = control.Desktop(threading.Event()), mock.Mock()
        line = control.reader.Line
        for rows, hit in (([line("Save", 50, 60), line("Save as", 90, 90)], True), ([line("Save", 1, 1), line("Save", 5, 5)], False), ([], False)):
            with mock.patch.object(control, "grab", lambda box: mock.Mock(width=desktop.mw, height=desktop.mh)), \
                    mock.patch.object(commands.reader, "read", lambda image: rows):
                if hit:
                    commands.point_at("save", desktop, ui)
                    self.assertEqual(ui.point.call_args[0], (desktop.left + 50, desktop.top + 60, "Save", False))
                else:
                    with self.assertRaises(commands.NotMine):
                        commands.point_at("save", desktop, ui)


class DevicesTest(unittest.TestCase):
    def test_looking_does_not_fail(self):
        self.assertIsInstance(system.devices(), str)
        self.assertIsInstance(system.printers(), list)
        self.assertIsInstance(system.button_down(), bool)


if __name__ == "__main__":
    unittest.main()
