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
