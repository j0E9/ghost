"""Checks files, commands, windows and follow-ups. Uses a temporary folder; no API calls, no mouse or keyboard."""

import os
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

import agent
import control
import files
import ghost
import shell
import system
from control import Stopped
from test_ghost import FakeClient, call


class FilesTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.home = os.path.realpath(folder.name)
        self.docs = os.path.join(self.home, "Documents")
        os.mkdir(self.docs)
        for target, name, value in ((files, "HOME", self.home), (files, "_to_bin", self.bin),
                                    (system, "user_folders", lambda: {"Documents": self.docs})):
            p = mock.patch.object(target, name, value)
            p.start()
            self.addCleanup(p.stop)
        self.ask, self.binned = mock.Mock(), []
        self.no = mock.Mock(side_effect=PermissionError("The user said no"))

    def bin(self, path):
        self.binned.append(path)
        os.rename(path, os.path.join(self.home, f"binned{len(self.binned)}"))

    def make(self, name, text="hello"):
        path = os.path.join(self.home, *name.split("/"))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
        return path

    def check(self):
        pass

    def test_paths(self):
        self.assertEqual(files.resolve("documents/a.txt"), os.path.join(self.docs, "a.txt"))
        self.assertEqual(files.resolve("~/x"), os.path.join(self.home, "x"))
        for bad in ("a.txt", "", "\\\\server\\share\\a.txt", "//server/share", "\\\\?\\C:\\x"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                files.resolve(bad)
        if system.OS == "Windows":
            for bad in ("C:x", "\\x", "~/a.txt:hidden"):
                with self.subTest(bad=bad), self.assertRaises(ValueError):
                    files.resolve(bad)

    def test_new_documents_are_free_and_never_overwrite(self):
        files.write("Documents/new/list.txt", "eggs", "new", self.no)
        self.assertEqual(files.read("Documents/new/list.txt", 0, self.no), "eggs")
        with self.assertRaises(ValueError):
            files.write("Documents/new/list.txt", "x", "new", self.ask)

    def test_programs_hidden_places_and_changes_ask(self):
        self.make("Documents/a.txt")
        for path, mode in (("~/run.bat", "new"), ("~/x.py", "new"), ("~/.config/a.txt", "new"), ("~/noending", "new"),
                           ("Documents/a.txt", "append"), ("Documents/a.txt", "replace")):
            with self.subTest(path=path, mode=mode), self.assertRaises(PermissionError):
                files.write(path, "x", mode, self.no)
        self.assertEqual(sorted(os.listdir(self.home)), ["Documents"])
        self.assertEqual(files.read("Documents/a.txt", 0, self.no), "hello")

    def test_replace_keeps_the_old_version_in_the_bin(self):
        path = self.make("Documents/a.txt")
        files.write("Documents/a.txt", "new", "replace", self.ask)
        self.assertEqual(self.binned, [path])
        self.assertEqual(files.read(path, 0, self.no), "new")
        self.assertEqual(os.listdir(self.docs), ["a.txt"])
        with mock.patch.object(files, "_to_bin", mock.Mock(side_effect=OSError("no bin"))), self.assertRaises(OSError):
            files.write("Documents/a.txt", "lost?", "replace", self.ask)
        self.assertEqual(files.read(path, 0, self.no), "new")
        self.assertEqual(os.listdir(self.docs), ["a.txt"])

    def test_reading_secrets_asks(self):
        for name in (".ssh/config", "Documents/passwords.txt", "Documents/.env", "Documents/prod.env",
                     "Documents/server.pem", "Documents/id_rsa", "AppData/x.txt", "Library/x.txt"):
            self.make(name)
            with self.subTest(name=name), self.assertRaises(PermissionError):
                files.read("~/" + name, 0, self.no)
        with self.assertRaises(PermissionError):
            files.read(sys.executable, 0, self.no)

    def test_a_link_does_not_get_around_the_rules(self):
        secret = self.make(".ssh/key.txt")
        link = os.path.join(self.docs, "notes.txt")
        try:
            os.symlink(secret, link)
        except OSError:
            self.skipTest("links are not allowed here")
        with self.assertRaises(PermissionError):
            files.read(link, 0, self.no)
        files.delete([link], self.ask, self.check)  # the link, not what it points to
        self.assertTrue(os.path.exists(secret))

    def test_read_in_parts_and_not_binary(self):
        self.make("Documents/long.txt", "ab" * files.READ_LIMIT)
        first = files.read("Documents/long.txt", 0, self.no)
        self.assertIn(f"start={files.READ_LIMIT}", first)
        self.assertNotIn("There is more", files.read("Documents/long.txt", files.READ_LIMIT, self.no))
        self.make("Documents/x.bin", "a\0b")
        with self.assertRaises(ValueError):
            files.read("Documents/x.bin", 0, self.no)

    def test_find(self):
        for name in ("Documents/Bank letter 2026.pdf", "Documents/deep/letter.txt", ".hidden/letter.txt",
                     "Documents/node_modules/letter.js"):
            self.make(name)
        found = files.find("letter", "", self.check)
        self.assertEqual(len(found.splitlines()), 2, found)
        self.assertIn("Bank", files.find("LETTER bank", "", self.check))
        self.assertIn("deep", files.find("*.txt", "Documents", self.check))
        with self.assertRaises(Stopped):
            files.find("x", "", mock.Mock(side_effect=Stopped))

    def test_move_and_copy(self):
        a, b = self.make("Documents/a.txt"), self.make("Documents/b.txt")
        items = [{"from": a, "to": "Documents/Old/a.txt"}, {"from": b, "to": "Documents/Old/b.txt"}]
        with self.assertRaises(PermissionError):
            files.move(items, False, self.no, self.check)
        self.assertTrue(os.path.exists(a))
        files.move(items, False, self.ask, self.check)
        self.ask.assert_called_once()
        self.assertIn("b.txt", self.ask.call_args[0][1])
        self.assertEqual(sorted(os.listdir(os.path.join(self.docs, "Old"))), ["a.txt", "b.txt"])
        self.make("Documents/a.txt", "other")
        with self.assertRaises(ValueError):  # never over another file
            files.move([{"from": a, "to": "Documents/Old"}], False, self.ask, self.check)
        with self.assertRaises(ValueError):
            files.move([{"from": "Documents/Old", "to": "Documents/Old/in"}], False, self.ask, self.check)
        files.move([{"from": "Documents/Old", "to": "Documents/New"}], True, self.ask, self.check)
        self.assertEqual(len(os.listdir(self.docs)), 3)

    def test_delete(self):
        path = self.make("Documents/a.txt")
        with self.assertRaises(PermissionError):
            files.delete([path], self.no, self.check)
        for whole in ("~", "Documents", os.path.dirname(self.home), os.path.abspath(os.sep)):
            with self.subTest(whole=whole), self.assertRaises(ValueError):
                files.delete([whole], self.ask, self.check)
        self.assertEqual(self.binned, [])
        files.delete([path], self.ask, self.check)
        self.assertEqual(self.binned, [path])

    def test_open_asks_before_anything_that_could_run(self):
        for name in ("Documents/a.pdf", "Documents/setup.exe", "Documents/x.lnk", "Documents/y.sh"):
            self.make(name)
        with mock.patch.object(system, "open_path") as opened:
            files.open_file("Documents/a.pdf", self.no)
            files.open_file("Documents", self.no)
            self.assertEqual(opened.call_count, 2)
            for name in ("setup.exe", "x.lnk", "y.sh"):
                with self.subTest(name=name), self.assertRaises(PermissionError):
                    files.open_file("Documents/" + name, self.no)
            self.assertEqual(opened.call_count, 2)

    def test_real_bin(self):
        mock.patch.stopall()
        with tempfile.NamedTemporaryFile(prefix="ghost-test-", dir=os.path.expanduser("~"), delete=False) as f:
            pass
        try:
            files._to_bin(f.name)
        finally:
            gone = not os.path.exists(f.name)
            if not gone:
                os.remove(f.name)
        self.assertTrue(gone)


class ShellTest(unittest.TestCase):
    windows = system.OS == "Windows"

    def test_output_and_exit_code(self):
        os.environ["ANTHROPIC_TEST"] = "sk-secret"
        self.addCleanup(os.environ.pop, "ANTHROPIC_TEST")
        out = shell.run("echo \"caf\u00e9 'one'  two\"\n" + ("echo \"[$env:ANTHROPIC_TEST]\"; exit 3" if self.windows
                                                    else "echo \"[$ANTHROPIC_TEST]\"; exit 3"), 60, lambda: None)
        self.assertEqual(out, "caf\u00e9 'one'  two\n[]\nExit code 3")

    def test_time_limit_and_stop_end_everything_it_started(self):
        marker = os.path.join(tempfile.gettempdir(), f"ghost-marker-{os.getpid()}")
        python = sys.executable.replace("'", "")
        code = f"import time; time.sleep(6); open({marker!r}, 'w')".replace('"', "'")
        script = os.path.join(tempfile.gettempdir(), f"ghost-late-{os.getpid()}.py")
        with open(script, "w") as f:
            f.write(code)
        self.addCleanup(os.remove, script)
        command = f"{'& ' if self.windows else ''}'{python}' '{script}'; echo late"
        started = time.monotonic()
        self.assertIn("Ended after 3 seconds", shell.run(command, 3, lambda: None))

        def stop():
            if time.monotonic() - begin > 2:
                raise Stopped
        begin = time.monotonic()
        with self.assertRaises(Stopped):
            shell.run(command, 60, stop)
        self.assertLess(time.monotonic() - started, 9)
        time.sleep(7)
        self.assertFalse(os.path.exists(marker), "the program it started was still running")

    def test_status(self):
        text = shell.status()
        for word in ("Memory", "Disk", "Documents"):
            self.assertIn(word, text)


class AgentTest(unittest.TestCase):
    def setUp(self):
        p = mock.patch.object(control.Desktop, "_grab", lambda *a: {"type": "image"})
        p.start()
        self.addCleanup(p.stop)
        self.desktop, self.ui = control.Desktop(threading.Event()), mock.Mock()

    def run_agent(self, *turns, earlier=()):
        self.client = FakeClient(*turns)
        agent.Agent(self.client, self.desktop, self.ui).run("do it", earlier)
        return self.client.requests[-1][-1]["content"]

    def test_every_command_is_shown_in_full_and_needs_a_yes(self):
        command = {"command": "echo hi", "purpose": "Say hi", "seconds": 20}
        with mock.patch.object(shell, "run", return_value="hi") as run:
            self.ui.approve.return_value = False
            result = self.run_agent([call("run_command", command, False)], "ok")
            self.assertTrue(result[0]["is_error"])
            run.assert_not_called()
            self.ui.approve.return_value = True
            self.run_agent([call("run_command", command, False)] * 2, "ok")
            self.assertEqual(run.call_count, 2)
        self.assertEqual(self.ui.approve.call_count, 3)
        self.assertEqual(self.ui.approve.call_args[0][1], "echo hi")

    def test_a_no_halts_what_follows(self):
        self.ui.approve.return_value = False
        with mock.patch.object(files, "delete", lambda paths, ask, check: ask("Delete?", "x")), \
                mock.patch.object(shell, "run") as run:
            result = self.run_agent([call("delete_files", {"paths": ["x"]}, False),
                                     call("run_command", {"command": "rm x", "purpose": "", "seconds": 1}, False)], "ok")
        self.assertEqual(result[1]["content"], agent.HALTED)
        run.assert_not_called()

    def test_windows_by_number(self):
        with mock.patch.object(system, "windows", lambda: [(7, "Notes"), (9, "Shell")]), \
                mock.patch.object(system, "window_exe", lambda w: min(system.SENSITIVE) if w == 9 else "notes"), \
                mock.patch.object(system, "raise_window") as front, mock.patch.object(system, "window_action") as act:
            self.ui.approve.return_value = False
            result = self.run_agent([call("list_windows", {}, False),
                                     call("use_window", {"number": 0, "action": "front"}, False),
                                     call("use_window", {"number": 1, "action": "close"}, False)], "ok")
            front.assert_called_once_with(7)
            act.assert_not_called()
            self.assertTrue(result[2]["is_error"])
            self.assertTrue(self.run_agent([call("use_window", {"number": 0, "action": "front"}, False)], "ok")[0]["is_error"])

    def test_follow_ups_know_what_came_before(self):
        self.run_agent("ok", earlier=[("open Notepad", "Opened Notepad")])
        text = self.client.requests[0][0]["content"][0]["text"]
        self.assertIn("open Notepad", text)
        self.assertIn("The request now: do it", text)

    def test_tools_are_well_formed(self):
        tools = [t for t in agent.TOOLS if "input_schema" in t]
        self.assertLessEqual(sum(t.get("strict", False) for t in tools), 20)  # the API's limit
        for t in tools:
            self.assertEqual(set(t["input_schema"]["required"]), set(t["input_schema"]["properties"]))
            self.assertIn(t["name"], {**agent.STATUS, "open": 1})


class CardTest(unittest.TestCase):
    def test_nothing_hides(self):
        self.assertEqual(ghost.spell_out("a\u202eb\u200b\r"), "a<202E>b<200B><000D>")
        long = "x" * 200
        self.assertEqual(ghost.spell_out(long).replace("\n", ""), long)
        self.assertEqual(max(map(len, ghost.spell_out("\u5b57" * 100).split("\n"))), 38)
        with self.assertRaises(ValueError):
            ghost.spell_out("echo ok\n" * 40)

    def test_memory_is_short(self):
        app = ghost.Ghost.__new__(ghost.Ghost)
        now = time.monotonic()
        app.past = [(now - 5000, "old", "x")] + [(now, str(i), "x") for i in range(9)]
        self.assertEqual([p[0] for p in app.earlier()], ["4", "5", "6", "7", "8"])


if __name__ == "__main__":
    unittest.main()
