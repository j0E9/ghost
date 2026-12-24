import unittest
from unittest.mock import Mock, patch

import timers
from agent import Agent


class AgentTimerTest(unittest.TestCase):
    @patch("timers.add", return_value="Started")
    def test_timer(self, add):
        agent = Agent(Mock(), Mock(), Mock())
        for seconds in (0, -1, True, 1.5, "30", timers.MOST + 1):
            with self.assertRaises(ValueError):
                agent.execute("set_timer", {"seconds": seconds}, False)
        for label in (None, "a" * 201):
            with self.assertRaises(ValueError):
                agent.execute("set_timer", {"seconds": 5, "label": label}, False)
        add.assert_not_called()
        result = agent.execute("set_timer", {"seconds": timers.MOST, "label": " tea "}, False)
        self.assertEqual(result, "Started")
        add.assert_called_once_with(timers.MOST, "tea")

    @patch("timers.add", return_value="Started")
    def test_timer_alone_needs_no_screenshot(self, add):
        desktop = Mock()
        agent = Agent(Mock(), desktop, Mock())
        call = Mock(id="timer", input={"seconds": 60}, toolset_name=None)
        call.name = "set_timer"
        agent.run_calls([call])
        add.assert_called_once_with(60, "")
        desktop.screenshot.assert_not_called()
