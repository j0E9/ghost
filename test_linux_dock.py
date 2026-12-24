"""Regression checks for the Linux dock without a window manager."""
import unittest
from unittest.mock import Mock

import system


@unittest.skipUnless(system.OS == "Linux", "Linux moves hidden windows offscreen")
class LinuxDockTest(unittest.TestCase):
    def test_hidden_frames_keep_the_original_position(self):
        win = Mock(spec=["geometry"])
        win.geometry.side_effect = ["420x60+120+720", None, None]
        system.fade_window(win, 0)
        system.fade_window(win, 0)
        system.fade_window(win, 0.5)
        win.geometry.assert_called_with("+120+720")
        self.assertIsNone(win.home)
        self.assertEqual(win.geometry.call_count, 3)
