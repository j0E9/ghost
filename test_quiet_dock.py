import unittest
from unittest.mock import Mock, patch

from dock import Dock, Spring


class QuietDockTest(unittest.TestCase):
    def setUp(self):
        self.d = d = Dock.__new__(Dock)
        d.kind, d.s = "listening", 1
        d.w, d.h = Spring(300), Spring(80)
        d.x, d.y, d.W, d.H, d.anchor = -1000, 500, 600, 300, -700
        d.left, d.top, d.mw, d.mh = -1400, 0, 1400, 800
        d.last_check = d.last_input_check = -1
        d.priority = d.blocked = False
        d.quiet_until = 0
        d.pointer = (0, 0)
        d.seen = Spring(0)
        for name in ("system", "typing_now"):
            p = patch("dock." + name)
            setattr(self, name, p.start())
            self.addCleanup(p.stop)
        self.system.foreground.return_value = None
        self.typing_now.return_value = False

    def test_pointer_and_delay(self):
        self.assertTrue(self.d._visible(1, 0, 0))
        self.assertFalse(self.d._visible(2, -700, 670))
        self.assertFalse(self.d._visible(2.3, 0, 0))
        self.assertTrue(self.d._visible(3, 0, 0))

    def test_typing(self):
        self.system.OS = "Windows"
        self.typing_now.return_value = True
        self.assertFalse(self.d._visible(1, 0, 0))
        self.typing_now.return_value = False
        self.assertFalse(self.d._visible(2, 0, 0))
        self.assertTrue(self.d._visible(3, 0, 0))

    def test_window_and_fullscreen(self):
        self.system.foreground.return_value = 1
        self.system.window_pid.return_value = -1
        self.system.is_desktop.return_value = self.system.fills.return_value = False
        self.system.window_rect.return_value = (-800, 0, -600, 760)
        for i, kind in enumerate(("note", "status", "listening", "heard")):
            self.d.kind = kind
            self.assertFalse(self.d._visible(i, 0, 0))
        self.system.window_rect.return_value = (-800, 0, -600, 600)
        self.assertTrue(self.d._visible(5, 0, 0))
        self.d.kind = "rest"
        self.assertTrue(self.d._visible(6, -700, 750))
        self.system.fills.return_value = True
        self.assertFalse(self.d._visible(7, 0, 0))
        self.d.kind = "note"
        self.assertFalse(self.d._visible(8, 0, 0))

    def test_priority_expires_on_rest(self):
        d = self.d
        for kind in ("question", "prompt", "settings", "reminder"):
            d.kind = kind
            self.assertTrue(d._visible(1, -700, 750))
        d.kind = "note"
        d.prioritize()
        self.assertTrue(d._visible(1, -700, 750))
        d.content = d.timer = None
        d.mood, d.surface, d.rest_size = Spring(0), Mock(), 40
        d.rest()
        self.assertFalse(d.priority)
