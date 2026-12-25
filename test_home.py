import unittest
from unittest.mock import Mock, patch

import home
from agent import Agent, TOOLS


class HomeTest(unittest.TestCase):
    def setUp(self):
        self.ui = Mock()
        self.agent = Agent(Mock(), Mock(), self.ui)
        config = patch("home.settings.home_connection", return_value=("https://example.invalid", "dummy"))
        self.config = config.start()
        self.addCleanup(config.stop)
        transport = patch("home.http.client.HTTPSConnection")
        self.client = transport.start()
        self.addCleanup(transport.stop)
        self.conn = self.client.return_value
        self.response = self.conn.getresponse.return_value
        self.response.status = 200

    def run_home(self, action, entity=""):
        return self.agent.execute("home_assistant", {"action": action, "entity_id": entity}, False)

    def test_setup(self):
        self.assertTrue(any(tool.get("name") == "home_assistant" for tool in TOOLS))
        self.config.return_value = ("", "")
        self.assertIn("not set up", self.run_home("list"))
        self.client.assert_not_called()

    def test_states(self):
        self.response.read.return_value = (
            b'[{"entity_id":"light.desk","state":"off","attributes":{"secret":1}},'
            b'{"entity_id":"light.hall","state":"on"},{"entity_id":"person.desk","state":"away"}]')
        self.assertEqual(self.run_home("list", "desk"), '[["light.desk", "off"]]')
        self.ui.approve.assert_not_called()

    def test_approval_each_time(self):
        for i, (domain, action, service) in enumerate([
            ("switch", "on", "turn_on"), ("light", "off", "turn_off"),
            ("script", "run", "turn_on"), ("scene", "run", "turn_on")], 1):
            entity = domain + ".desk"
            self.run_home(action, entity)
            self.assertEqual(self.ui.approve.call_count, i)
            self.assertIn(entity, self.ui.approve.call_args.args[0])
            self.assertEqual(self.conn.request.call_args.args[:3],
                             ("POST", f"/api/services/{domain}/{service}", '{"entity_id": "' + entity + '"}'))

    def test_denied(self):
        self.ui.approve.return_value = False
        with self.assertRaises(PermissionError):
            self.run_home("run", "script.desk")
        self.client.assert_not_called()

    def test_invalid(self):
        for entity in ("light.all", "lock.front", "switch.a,b", "script.test", "light.a/other"):
            with self.assertRaises(ValueError):
                self.run_home("on", entity)
        self.client.assert_not_called()

    def test_connection(self):
        with self.assertRaises(ValueError):
            home.request("http://example.invalid", "dummy", "states")
        self.response.status = 302
        with self.assertRaisesRegex(RuntimeError, "302"):
            self.run_home("list")
        self.conn.request.assert_called_once()
        self.conn.close.assert_called_once()

    @patch("home.secure.context")
    def test_https_uses_system_certificates(self, context):
        self.response.read.return_value = b"[]"
        self.run_home("list")
        self.client.assert_called_once_with("example.invalid", None, timeout=8, context=context.return_value)
