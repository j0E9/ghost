import unittest
from types import SimpleNamespace as NS
from unittest.mock import Mock

import agent


class WebToolsTest(unittest.TestCase):
    def setUp(self):
        self.ui = Mock()
        self.a = agent.Agent(Mock(), Mock(), self.ui)
        self.item = {"title": "Video", "url": "https://example.org/watch?v=123", "note": "Demo"}

    def test_limit_and_protocol(self):
        for bad in ("file:///x", "javascript:alert(1)", "//example.org", "https://", "http://example.org:99999",
                    "https://a@b", "https://a\\b", "https://a b", "https://a\n.com", "https://a\u202e.com"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.a.execute("show_links", {"title": "Pick", "items": [self.item, dict(self.item, url=bad)]}, False)
        for items in ([], [self.item] * 9, "x", [None]):
            with self.assertRaises(ValueError):
                self.a.execute("show_links", {"title": "Pick", "items": items}, False)
        self.ui.show_links.assert_not_called()

    def test_cards(self):
        self.ui.show_links.return_value = "Closed"
        args = {"title": "Which one?", "items": [self.item] * 8}
        self.assertEqual(self.a.execute("show_links", args, False), "Closed")
        self.ui.show_links.assert_called_once_with("Which one?", args["items"])
        self.a.execute("show_pictures", {"query": "  pangolin "}, False)
        self.ui.show_pictures.assert_called_once_with("pangolin")
        for query in (" ", "a" * 81, None):
            with self.assertRaises(ValueError):
                self.a.execute("show_pictures", {"query": query}, False)

    def test_resume_search(self):
        create = self.a.client.beta.messages.create
        block = NS(type="server_tool_use", name="web_search")
        show = NS(type="tool_use", name="show_links", id="1", input={"title": "Pick", "items": [self.item]})
        self.ui.show_links.return_value = "Closed"
        create.side_effect = [
            NS(stop_reason="pause_turn", content=[block], container=NS(id="search-session")),
            NS(stop_reason="tool_use", content=[show]),
            NS(stop_reason="end_turn", content=[NS(type="text", text="Closed")])]
        self.assertEqual(self.a.run("Find a video about otters"), "Closed")
        self.assertNotIn("container", create.call_args_list[0].kwargs)
        self.assertEqual(create.call_args_list[1].kwargs["container"], "search-session")
        args = create.call_args.kwargs
        self.assertEqual(args["container"], "search-session")
        self.assertIn("web_search_20260318", [t.get("type") for t in args["tools"]])
        self.assertIn("web_fetch_20260318", [t.get("type") for t in args["tools"]])
        self.assertEqual(args["messages"][1], {"role": "assistant", "content": [block]})
        names = {t.get("name") for t in args["tools"]}
        self.assertTrue({"web_search", "web_fetch", "show_links", "show_pictures"} <= names)
        self.a.desktop.screenshot.assert_called_once()

    def test_visible_card_ends_the_turn(self):
        create = self.a.client.beta.messages.create
        show = NS(type="tool_use", name="show_pictures", id="1", input={"query": "otter"})
        create.return_value = NS(stop_reason="tool_use", content=[show, show])
        self.ui.card = False

        def display(query):
            self.ui.card = True
            return "Here are the pictures"

        self.ui.show_pictures.side_effect = display
        self.assertEqual(self.a.run("Show otters"), "Here are the pictures")
        self.ui.show_pictures.assert_called_once()
        create.assert_called_once()
