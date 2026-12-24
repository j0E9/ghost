import unittest
from unittest.mock import Mock, patch

from agent import Agent


class SceneTest(unittest.TestCase):
    @patch("agent.ask")
    def test_decline(self, ask):
        agent = Agent(Mock(), Mock(), Mock())
        agent.frames = [(3, {})]
        agent.ui.approve.return_value = False
        self.assertIn("Cancelled", agent.run("Explain this scene"))
        ask.assert_not_called()
        agent.desktop.screenshot.assert_not_called()
        self.assertFalse(agent.frames)

    @patch("agent.ask")
    def test_scene_context(self, ask):
        ask.return_value = Mock(stop_reason="end_turn", content=[Mock(type="text", text="A door opens.")])
        agent = Agent(Mock(), Mock(), Mock())
        agent.ui.approve.return_value = True
        live = agent.desktop.screenshot.return_value
        agent.frames = [(age, {"type": "image", "source": str(age)}) for age in range(93, 0, -3)]
        self.assertEqual(agent.run("What just happened?"), "A door opens.")
        question = agent.ui.approve.call_args.args[0]
        self.assertIn("30 saved screenshots", question)
        self.assertIn("Claude", question)
        blocks = ask.call_args.args[1][0]["content"]
        self.assertEqual(len(blocks), 62)
        for index, age in enumerate(range(90, 0, -3)):
            self.assertIn(f"{age} seconds ago", blocks[index * 2]["text"])
            self.assertEqual(blocks[index * 2 + 1]["source"], str(age))
        self.assertIn("What just happened?", blocks[-2]["text"])
        self.assertIn("Live screenshot", blocks[-2]["text"])
        self.assertIs(blocks[-1], live)
        agent.run("What time is it?")
        agent.ui.approve.assert_called_once()
        self.assertEqual(len(ask.call_args.args[1][0]["content"]), 2)
