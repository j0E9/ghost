"""Checks how Ghost notices, judges and uses connected devices. Made-up devices only: no scans, no network, no API calls."""

import importlib
import os
import queue
import socket
import sys
import tempfile
import threading
import unittest
from types import SimpleNamespace as NS
from unittest import mock

import commands
import devices
import ghost
import netcheck
import system
from agent import Agent, study
from system import usb

ROUTER = ("192.168.1.1", "aa:00:00:00:00:01")


def thing(key="usb:0781:5581:42", how="USB", name="SanDisk Ultra", does=("storage",), **more):
    return usb.device(key, how, name, "SanDisk", does, **{"id": "0781:5581", **more})


def other_system(name):
    """system/linux.py or system/mac.py, on any computer, for the parts that only read text."""
    if name == {"win32": "windows", "darwin": "mac"}.get(sys.platform, "linux"):
        return importlib.import_module("system." + name)
    fakes = ("Xlib", "Xlib.ext", "Xlib.protocol", "AppKit", "ApplicationServices", "objc", "Quartz", "Foundation", "Vision")
    with mock.patch.dict(sys.modules, {n: mock.MagicMock() for n in fakes}):
        module = importlib.import_module("system." + name)
    sys.modules.pop("system." + name, None)
    return module


class Base(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = folder.name
        for patch in (mock.patch.dict(os.environ, GHOST_SETTINGS=os.path.join(folder.name, "settings.json")),
                      mock.patch.object(system, "device_folders", lambda d: [])):
            patch.start()
            self.addCleanup(patch.stop)
        self.now, self.asked = [], []
        self.net = mock.Mock(where=lambda: None, name=lambda: "Home")
        self.watch = self.new_watch()

    def new_watch(self):
        return devices.Watch(self.asked.append, lambda: [dict(d) for d in self.now], self.net)

    def look(self, times=2):
        for _ in range(times):
            self.watch.check_ports()

    def plug(self, *found):
        self.now += found
        self.look(6)


class WatchTest(Base):
    def test_first_start_is_quiet_then_new_things_are_asked_about_once(self):
        self.now = [thing("usb:1:1:", name="Old mouse", does=["mouse"])]
        self.look()
        self.assertEqual(self.asked, [])
        self.plug(thing())
        self.assertEqual([d["name"] for d in self.asked], ["SanDisk Ultra"])
        self.watch.answer(self.asked[0], True)
        self.now.pop()
        self.look()
        self.plug(thing())  # connected again, also after a restart
        self.watch = self.new_watch()
        self.look()
        self.assertEqual(len(self.asked), 1)

    def test_connected_while_ghost_was_closed(self):
        self.look()
        self.watch = self.new_watch()
        self.plug(thing())
        self.assertEqual(len(self.asked), 1)

    def test_no_answer_is_not_a_yes(self):
        self.look()
        self.plug(thing())
        self.assertEqual(self.watch.memory.state(self.asked[0]), "new")
        self.now.clear()
        self.look()
        self.plug(thing())
        self.assertEqual(len(self.asked), 2)

    def test_a_known_device_that_grows_a_keyboard(self):
        self.now = [thing()]
        self.look(5)
        self.now = [thing(does=["storage", "keyboard"])]
        self.look()
        self.assertEqual(self.asked[0]["trouble"][0][0], 2)
        self.assertIn("now it also acts as a keyboard", self.asked[0]["trouble"][0][1])
        self.assertEqual(self.watch.memory.state(self.asked[0]), "new")  # the old answer no longer counts

    def test_waits_until_all_parts_are_there(self):
        self.look()
        self.now = [thing(does=["keyboard"])]
        self.look(1)
        self.now = [thing(does=["keyboard", "network"])]
        self.look(1)
        self.assertEqual(self.asked, [])
        self.look(1)
        self.assertEqual(self.asked[0]["does"], ["keyboard", "network"])

    def test_damaged_memory(self):
        for text in ("", "[]", '{"known": [], "networks": {}, "started": true}', '{"known": {"a": 1, "b": {"state": "yes"}}}'):
            with open(devices.Memory.path(), "w") as f:
                f.write(text)
            self.assertEqual(devices.Memory().known, {})

    def test_network(self):
        seen = {"192.168.1.5": "aa:00:00:00:00:05"}
        self.net = mock.Mock(where=lambda: ROUTER, sweep=mock.Mock(side_effect=lambda stop: dict(seen)))
        self.net.name = lambda: "Home"
        self.watch = self.new_watch()
        self.watch.check_network()
        self.net.sweep.assert_not_called()  # nothing before the user says yes
        self.assertEqual([d["how"] for d in self.asked], ["your network"])
        self.watch.answer(self.asked.pop(), True)
        self.watch.check_network()
        self.assertEqual(self.asked, [])  # who is there the first time is known
        seen["192.168.1.9"] = "aa:00:00:00:00:09"
        self.watch.swept = 0
        with mock.patch.object(netcheck, "identify", return_value={"name": "Camera", "maker": "", "ports": [23, 554], "does": ["camera"]}):
            self.watch.check_network()
        self.assertEqual((self.asked[0]["name"], self.asked[0]["trouble"][0][0]), ("Camera", 2))
        self.watch.answer(self.watch.router, False)
        self.watch.swept = 0
        self.net.sweep.reset_mock()
        self.watch.check_network()
        self.net.sweep.assert_not_called()


class JudgeTest(Base):
    def levels(self, **more):
        return [level for level, _ in devices.judge(thing(**more))]

    def test_devices(self):
        self.assertEqual(self.levels(), [])
        self.assertEqual(self.levels(does=["mouse"]), [])
        self.assertEqual(self.levels(does=["keyboard", "mouse"]), [1])
        self.assertEqual(self.levels(does=["keyboard", "storage"]), [2])
        self.assertEqual(self.levels(does=["keyboard"], id="2341:8036"), [2])  # an Arduino
        self.assertEqual(self.levels(does=["serial"], id="2341:0043"), [])
        self.assertEqual(self.levels(name="\u202e\u200b"), [1])

    def test_drive(self):
        for name in ("autorun.inf", "holiday.jpg", "invoice.pdf.exe", "setup.exe"):
            open(os.path.join(self.folder, name), "w").close()
        found = devices.judge(thing(folders=[self.folder]))
        self.assertEqual([level for level, _ in found], [2, 1, 1])
        self.assertIn("invoice.pdf.exe", found[0][1])

    def test_card_shows_everything_and_cannot_be_forged(self):
        device = thing(name="Safe\n\nNo signs of trouble\u202e " + "x" * 300, does=["keyboard", "storage"], ports=["COM3"])
        device["trouble"] = devices.judge(device)
        question, detail = devices.card(device, True)
        self.assertTrue(question.startswith("Warning"))
        self.assertLess(len(question), 200)
        self.assertNotIn("\n", question)
        self.assertNotIn("\u202e", question)
        for words in ("DANGER", "COM3", "If yes", "on your API key", "If no"):
            self.assertIn(words, detail)
        ghost.spell_out(detail)  # fits on the card
        plain = devices.card(thing())[1]
        self.assertIn("not a guarantee", plain)


class NetcheckTest(unittest.TestCase):
    def test_only_home_addresses(self):
        for ip, fine in (("192.168.1.4", True), ("10.0.0.1", True), ("172.20.1.1", True), ("8.8.8.8", False), ("127.0.0.1", False),
                         ("169.254.1.1", False), ("172.32.0.1", False), ("COM3", False), ("example.com", False)):
            self.assertEqual(netcheck.private(ip), fine, ip)
        with self.assertRaises(ValueError):
            netcheck.identify("8.8.8.8")

    def test_an_introduction_cannot_send_ghost_elsewhere(self):
        for place, asked in (("http://192.168.1.9:80/d.xml", True), ("http://192.168.1.1/d.xml", False),
                             ("http://example.com/", False), ("file:///etc/passwd", False)):
            with mock.patch.object(netcheck.socket, "socket") as s, mock.patch.object(
                    netcheck, "fetch", return_value="<friendlyName>TV</friendlyName><modelName>X1</modelName>") as fetch:
                s.return_value.__enter__.return_value.recvfrom.return_value = (
                    f"HTTP/1.1 200 OK\r\nLOCATION: {place}\r\n\r\n".encode(), ("192.168.1.9", 1900))
                told = netcheck.introduce("192.168.1.9")
            self.assertEqual((fetch.called, told.get("name")), (asked, "TV (X1)" if asked else None), place)

    def test_talk(self):
        server = socket.create_server(("127.0.0.1", 0))
        self.addCleanup(server.close)

        def answer():
            with server.accept()[0] as c:
                c.sendall(b"you said " + c.recv(100))
        threading.Thread(target=answer, daemon=True).start()
        with mock.patch.object(netcheck, "private", return_value=True):
            self.assertEqual(netcheck.talk(("127.0.0.1", server.getsockname()[1]), "hi", lambda: None), "you said hi")


class AgentTest(Base):
    def setUp(self):
        super().setUp()
        self.look()
        self.ui = mock.Mock()
        self.agent = Agent(mock.Mock(), mock.Mock(), self.ui)
        self.agent.devices = self.watch

    def use(self, action, device="sandisk", **more):
        return self.agent.execute("use_device", {"device": device, "action": action, "port": "", "speed": 0, "text": "", **more}, False)

    def test_files_on_a_drive_need_a_yes(self):
        drive = os.path.join(self.folder, "drive")
        os.mkdir(drive)
        with open(os.path.join(drive, "a.txt"), "w") as f:
            f.write("hello")
        read = lambda: self.agent.execute("read_file", {"path": os.path.join(drive, "a.txt"), "start": 0}, False)
        with mock.patch.object(system, "device_folders", lambda d: [drive]):
            self.plug(thing())
        self.ui.approve.return_value = False
        with self.assertRaises(PermissionError):
            read()
        self.ui.approve.return_value = True
        self.assertIn("hello", read())
        self.watch.answer(self.asked[0], False)
        self.ui.approve.reset_mock()
        with self.assertRaisesRegex(PermissionError, "said no"):
            read()
        self.ui.approve.assert_not_called()

    def test_send_always_asks_and_shows_the_text(self):
        self.plug(thing(name="Arduino Uno", does=["serial"], ports=["COM3"]))
        self.watch.answer(self.asked[0], True)
        with mock.patch.object(netcheck, "talk", return_value="ok") as talk:
            for n in (1, 2):
                self.assertIn("ok", self.use("send", "arduino", port="com3", speed=9600, text="LED 1\n"))
                self.assertEqual(self.ui.approve.call_count, n)
            self.assertEqual(self.ui.approve.call_args.args, ("Send this to Arduino Uno, COM3 at 9600 baud?", "LED 1\n"))
            self.assertEqual(talk.call_args.args[0], ("COM3", 9600))
            for wrong in ({"port": "COM4", "speed": 9600, "text": "x"}, {"port": "COM3", "speed": 9600, "text": ""},
                          {"port": "COM3", "speed": 1, "text": "x"}):
                with self.assertRaises(ValueError):
                    self.use("send", "arduino", **wrong)
            self.ui.approve.return_value = False
            with self.assertRaises(PermissionError):
                self.use("send", "arduino", port="COM3", speed=9600, text="x")
            self.assertEqual(talk.call_count, 2)

    def test_study(self):
        answer = NS(stop_reason="end_turn", content=[NS(type="text", text="A USB drive.\nIt just works.")])
        client = mock.Mock()
        client.beta.messages.create.return_value = answer
        device = thing(key="usb:0781:5581:SECRETSERIAL")
        self.assertIn("USB drive", study(client, device))
        sent = client.beta.messages.create.call_args.kwargs
        self.assertNotIn("SECRETSERIAL", str(sent["messages"]))
        self.assertEqual([t["name"] for t in sent["tools"]], ["web_search"])  # it can do nothing else
        self.plug(device)
        self.watch.answer(self.asked[0], True)
        self.watch.learned(device, "It just works.")
        self.assertIn("It just works.", self.use("info"))
        answer.stop_reason = "refusal"
        with self.assertRaises(RuntimeError):
            study(client, device)

    def test_turned_off(self):
        self.agent.devices = None
        with self.assertRaisesRegex(ValueError, "settings"):
            self.use("info")


class CommandTest(Base):
    def run_it(self, text):
        command = commands.parse(text)
        self.assertEqual(command.name, "devices", text)
        return commands.run(command, mock.Mock(), self.ui)

    def test_phrases(self):
        for text, wanted in (("what's connected to my PC?", "list"), ("list my devices", "list"), ("check my devices for threats", "check"),
                             ("scan my USB drive", "check"), ("allow SanDisk Ultra", "allow"), ("block the device SanDisk", "block"),
                             ("forget my devices", "forget"), ("stop watching my network", "network"), ("watch my network", "network")):
            self.assertEqual(commands.parse(text).arg[0], wanted, text)
        for text in ("scan my documents for typos", "what's connected to the third light", "stop using so many tabs"):
            command = commands.parse(text)
            self.assertFalse(command and command.name == "devices", text)
        self.assertEqual(commands.parse("stop watching").name, "watch")

    def test_doing_it(self):
        self.look()
        self.ui = mock.Mock(devices=self.watch)
        self.plug(thing())
        self.assertIn("SanDisk Ultra", self.run_it("list my devices"))
        self.run_it("block the device sandisk")
        self.assertEqual(self.watch.memory.state(self.now[0]), "no")
        self.ui.approve.return_value = False
        self.run_it("allow sandisk")
        self.assertEqual(self.watch.memory.state(self.now[0]), "no")
        self.ui.approve.return_value = True
        self.run_it("allow sandisk")
        self.assertEqual(self.watch.memory.state(self.now[0]), "yes")
        with self.assertRaises(commands.NotMine):
            self.run_it("allow cookies")
        self.assertIn("No signs of trouble", self.run_it("check my devices"))


class SystemsTest(unittest.TestCase):
    def test_this_computer(self):
        for device in system.connected():
            self.assertEqual(set(device) - {"folders"}, set(usb.device("", "")))
        found = system.network()
        self.assertTrue(found is None or isinstance(found[1], dict))

    def test_monitor(self):
        edid = bytearray(128)
        edid[:8], edid[8:12] = b"\0\xff\xff\xff\xff\xff\xff\0", bytes([0x36, 0x69, 0xb9, 0x30])
        edid[54:72] = b"\0\0\0\xfc\0MSI MP223\n   "
        self.assertEqual(usb.monitor(bytes(edid)), ("MSI MP223", "msi30b9-00000000"))
        self.assertIsNone(usb.monitor(b"junk"))

    @unittest.skipUnless(system.OS == "Windows", "the Windows registry")
    def test_windows(self):
        windows = importlib.import_module("system.windows")  # system.windows itself is a function
        row = lambda node, box, guid="", ids=(), name="": (node, {
            "ContainerID": box, "ClassGUID": guid, "FriendlyName": name, "DeviceDesc": "@x.inf,%y%;USB Input Device", "Mfg": "@a;Acme",
            "CompatibleIDs": list(ids)})
        found = windows._group([
            row("USB\\VID_1234&PID_5678\\SER1", "{a}"),
            row("USB\\VID_1234&PID_5678&MI_00\\6&1", "{a}", ids=["USB\\Class_03&SubClass_01&Prot_01"]),
            row("USBSTOR\\DISK&VEN_X\\SER1&0", "{a}", "{4d36e967-e325-11ce-bfc1-08002be10318}"),
            row("USB\\VID_1234&PID_0001\\6&2&0&1", "{h}", ids=["USB\\DevClass_09&SubClass_00&Prot_00"]),
            row("HID\\INSIDE\\1", "{00000000-0000-0000-ffff-ffffffffffff}", "{4d36e96b-e325-11ce-bfc1-08002be10318}"),
            row("SWD\\PRINTENUM\\1", "{p}", "{1ed2bbf9-11f0-4084-b21f-ad83a8e6dcdc}", name="Microsoft Print to PDF"),
        ], lambda node: "Magic Stick", lambda node, name: None)
        self.assertEqual([(d["key"], d["name"], d["maker"], d["does"]) for d in found],
                         [("usb:1234:5678:SER1", "Magic Stick", "Acme", ["keyboard", "storage"])])

    @unittest.skipIf(system.OS == "Windows", "these file names are not possible on Windows")
    def test_linux_usb(self):
        linux = other_system("linux")
        with tempfile.TemporaryDirectory() as root:
            def put(place, **files):
                os.makedirs(os.path.join(root, place), exist_ok=True)
                for name, text in files.items():
                    with open(os.path.join(root, place, name), "w") as f:
                        f.write(text + "\n")
            put("usb1", idVendor="1d6b", idProduct="0002", bDeviceClass="09")
            put("1-1", idVendor="2341", idProduct="0043", bDeviceClass="02", product="Uno", manufacturer="Arduino", serial="77")
            put("1-1/1-1:1.0", bInterfaceClass="08", bInterfaceSubClass="06", bInterfaceProtocol="50")
            os.makedirs(os.path.join(root, "1-1/1-1:1.0/host6/block/sdb/sdb1"))
            os.makedirs(os.path.join(root, "1-1/1-1:1.0/tty/ttyACM0"))
            found = linux._usb(root)
        self.assertEqual([(d["key"], d["name"], d["does"], d["ports"], d["nodes"]) for d in found],
                         [("usb:2341:0043:77", "Uno", ["serial", "storage"], ["/dev/ttyACM0"], ["sdb"])])

    def test_linux_network(self):
        routes = ("Iface Destination Gateway Flags RefCnt Use Metric Mask MTU Window IRTT\n"
                  "wlan0 00000000 0101A8C0 0003 0 0 600 00000000 0 0 0\n")
        table = ("IP address HW type Flags HW address Mask Device\n192.168.1.1 0x1 0x2 AA:00:00:00:00:01 * wlan0\n"
                 "192.168.1.7 0x1 0x0 00:00:00:00:00:00 * wlan0\n172.17.0.2 0x1 0x2 02:42:ac:11:00:02 * docker0\n")
        self.assertEqual(other_system("linux")._neighbours(routes, table), ("192.168.1.1", {"192.168.1.1": "aa:00:00:00:00:01"}))
        self.assertIsNone(other_system("linux")._neighbours("Iface\n", table))

    def test_mac(self):
        mac = other_system("mac")
        drive = {"idVendor": 0x0781, "idProduct": 0x5581, "bDeviceClass": 0, "USB Product Name": "Ultra", "USB Serial Number": "42",
                 "IORegistryEntryChildren": [{"bInterfaceClass": 8, "bInterfaceSubClass": 6, "bInterfaceProtocol": 80,
                                              "IORegistryEntryChildren": [{"BSD Name": "disk4"}]}]}
        port = {"idVendor": 0x1a86, "idProduct": 0x7523, "bDeviceClass": 255, "IORegistryEntryChildren": [
            {"bInterfaceClass": 255, "bInterfaceSubClass": 1, "bInterfaceProtocol": 2, "IORegistryEntryChildren": [
                {"IOCalloutDevice": "/dev/cu.usbserial-1"}]}]}
        hub = {"idVendor": 1, "idProduct": 2, "bDeviceClass": 9, "IORegistryEntryChildren": [drive, port]}
        self.assertEqual([(d["key"], d["does"], d["ports"], d["nodes"]) for d in mac._usb([hub, drive])],
                         [("usb:0781:5581:42", ["storage"], [], ["disk4"]),
                          ("usb:1a86:7523:", ["serial"], ["/dev/cu.usbserial-1"], [])])
        blue = mac._bluetooth({"SPBluetoothDataType": [{"device_connected": [{"Keys": {
            "device_address": "AA:BB:CC:00:11:22", "device_minorType": "Keyboard"}}]}]})
        self.assertEqual([(d["key"], d["does"]) for d in blue], [("bluetooth:aabbcc001122", ["keyboard"])])
        self.assertEqual(mac._neighbours("   gateway: 192.168.1.1\n  interface: en0\n",
                                         "? (192.168.1.1) at aa:0:0:0:0:1 on en0 ifscope [ethernet]\n"
                                         "? (192.168.1.8) at (incomplete) on en0 ifscope [ethernet]\n"),
                         ("192.168.1.1", {"192.168.1.1": "aa:00:00:00:00:01"}))


class CardTest(Base):
    """The part of the app that asks, without a screen."""

    def setUp(self):
        super().setUp()
        self.look()
        self.watch.start = lambda: None
        self.watch.thread = mock.Mock(is_alive=lambda: True)
        self.app = NS(devices=self.watch, task=None, talk=None, q=queue.Queue(), root=mock.Mock(), flash=mock.Mock(),
                      dock=NS(kind="rest", blocked=False, content=object(), rest=mock.Mock()), open_question=mock.Mock())
        self.app.device_answered = lambda *a: ghost.Ghost.device_answered(self.app, *a)
        self.app.ask_device = lambda *a: ghost.Ghost.ask_device(self.app, *a)
        patch = mock.patch.object(system, "foreground", return_value=0)
        patch.start()
        self.addCleanup(patch.stop)
        self.plug(thing())
        self.device = self.asked[0]

    def test_yes_and_no(self):
        for yes, state in ((True, "yes"), (False, "no")):
            self.watch.memory.known.clear()
            self.app.ask_device(self.device, False)
            self.assertEqual(self.watch.memory.state(self.device), "new")
            self.app.open_question.call_args.args[1](yes)
            self.assertEqual(self.watch.memory.state(self.device), state)

    def test_waits_while_busy(self):
        for busy in (dict(task=object()), dict(dock=NS(kind="prompt", blocked=False)), dict(dock=NS(kind="rest", blocked=True))):
            with mock.patch.multiple(self.app, **busy):
                self.app.ask_device(self.device, False)
            self.app.open_question.assert_not_called()
        self.device["trouble"] = [(2, "bad")]
        with mock.patch.object(self.app.dock, "blocked", True):
            self.app.ask_device(self.device, False)  # danger does not wait for the film to end
        self.app.open_question.assert_called_once()

    def test_unplugged_before_the_card_showed(self):
        self.now.clear()
        self.look()
        self.app.ask_device(self.device, False)
        self.app.open_question.assert_not_called()


if __name__ == "__main__":
    unittest.main()
