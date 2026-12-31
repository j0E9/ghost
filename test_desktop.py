"""Drives the whole app on a real desktop: mouse, keyboard, hotkeys, drawing, reading, the dock.

It takes over the mouse and keyboard for about a minute, so it only runs when asked. Do not use the
computer meanwhile; it gives up when its own window is not in front.

    GHOST_DESKTOP=1 python -m unittest -v test_desktop        (macOS, Linux)
    $env:GHOST_DESKTOP=1; python -m unittest -v test_desktop  (Windows PowerShell)

Everything happens in a window it opens itself. No API calls, no microphone.
"""

import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest

TARGET = r"""
import os, sys, tkinter as tk
if sys.platform == "win32":
    import ctypes; ctypes.windll.shcore.SetProcessDpiAwareness(2)
state, left, top = sys.argv[1], *sys.argv[2:4]
r = tk.Tk(); r.title("Ghost test window"); r.geometry(f"700x420+{left}+{top}")
clicks = []
b = tk.Label(r, text="TARGET 4821", font=("Helvetica", -28), bg="white", fg="black", height=2)
b.pack(fill="x")
b.bind("<Button-1>", lambda e: clicks.append("single")); b.bind("<Double-Button-1>", lambda e: clicks.append("double"))
t = tk.Text(r, font=("Helvetica", -18), bg="white", fg="black"); t.pack(fill="both", expand=True)
if sys.platform.startswith("linux"):  # plain Tk uses other keys for this there
    t.bind("<Control-a>", lambda e: t.tag_add("sel", "1.0", "end") or "break")
if sys.platform == "darwin":
    t.bind("<Command-Up>", lambda e: t.see("1.0") or t.mark_set("insert", "1.0") or "break")
def tell():
    with open(state, "w", encoding="utf-8") as f:
        f.write("|".join([f"{t.yview()[0]:.3f}", str(r.winfo_width()), str(b.winfo_rootx()), str(b.winfo_rooty()),
                          str(b.winfo_width()), str(b.winfo_height()), str(os.getpid()), ",".join(clicks), t.get("1.0", "1.60")]))
    r.after(60, tell)
def front():
    r.lift(); r.focus_force(); t.focus_set()
def fill():
    t.insert("end", "".join(f"\nLine {i}" for i in range(200))); t.mark_set("insert", "1.0"); t.see("1.0")
r.after(300, front); r.after(900, front); r.after(400, fill); tell(); r.mainloop()
"""


@unittest.skipUnless(os.environ.get("GHOST_DESKTOP"), "set GHOST_DESKTOP=1 to let it use the mouse and keyboard")
class DesktopTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        global commands, control, ghost, settings, system
        import commands
        import control
        import ghost
        import settings
        import system
        cls.folder = tempfile.TemporaryDirectory()
        os.environ["GHOST_SETTINGS"] = os.path.join(cls.folder.name, "settings.json")  # not the user's own
        settings.sign_in = lambda: None
        settings.DEFAULTS["devices"] = False  # a card about a new device would get in the way
        ghost.Ghost.welcome = lambda self: None
        cls.state_file = os.path.join(cls.folder.name, "state.txt")
        script = os.path.join(cls.folder.name, "target.py")
        with open(script, "w", encoding="utf-8") as f:
            f.write(TARGET)
        cls.mic = ghost.Listener.start
        ghost.Listener.start = lambda self: None  # leave the microphone alone
        cls.problem = system.cannot_control()
        cls.app = ghost.Ghost()
        cls.dock = cls.app.dock
        _, left, top, w, h = system.monitors()[0]
        cls.target = subprocess.Popen([sys.executable, script, cls.state_file, str(left + 120), str(top + 90)])
        cls.wait(3)
        for _ in range(8):  # a new window does not always come to the front by itself
            if system.OS == "Windows" or system.window_pid(system.foreground()) == cls.target.pid:
                break
            window = next((w for w, _ in system.windows() if system.window_pid(w) == cls.target.pid),
                          (cls.target.pid, 0) if system.OS == "macOS" else None)
            if window:
                system.focus(window)
            cls.wait(1)

    @classmethod
    def tearDownClass(cls):
        cls.target.kill()
        cls.target.wait()
        cls.app.quit()
        ghost.Listener.start = cls.mic
        cls.folder.cleanup()

    def setUp(self):
        """Never type or click while somebody is using the computer: that would land in their window."""
        if type(self).in_use:
            self.skipTest("somebody is using this computer")
        if self.target.poll() is None and not self._testMethodName.startswith("test_00"):
            end = time.time() + 5
            while system.window_pid(system.foreground()) != self.state()["pid"]:
                if time.time() > end:
                    type(self).in_use = True
                    self.fail("Another window is in front, so nothing more is typed or clicked. "
                              "Leave the mouse and keyboard alone and run this again")
                self.wait(0.1)

    # -- helpers --
    in_use = False

    @classmethod
    def wait(cls, seconds):
        end = time.time() + seconds
        while time.time() < end:
            cls.app.root.update()
            time.sleep(0.004)

    def until(self, check, what, seconds=12):
        end = time.time() + seconds
        while time.time() < end:
            self.wait(0.03)
            if check():
                return
        self.fail(f"{what}. State: {self.state()}, dock: {self.dock.kind} {self.note()!r}{self.more()}")

    def state(self):
        for _ in range(20):
            try:
                with open(self.state_file, encoding="utf-8") as f:
                    parts = f.read().split("|", 8)
            except OSError:
                parts = []
            if len(parts) == 9:
                names = "scroll", "width", "x", "y", "w", "h", "pid", "clicks", "text"
                return dict(zip(names, [float(parts[0]), *map(int, parts[1:7]), *parts[7:]]))
            self.wait(0.05)
        self.fail("The test window is not reporting")

    def note(self):
        try:
            return self.dock.content.winfo_children()[0].winfo_children()[0].cget("text")
        except Exception:
            return ""

    def ask(self, text):
        self.assertTrue(self.app.get_ready(), self.note())
        self.app.submit(text)
        self.until(lambda: not self.app.task, f"{text!r} did not finish", 40)
        return self.note()

    def show_everything(self):
        if system.OS == "macOS":  # its screenshots leave Ghost out
            import AppKit
            for window in AppKit.NSApplication.sharedApplication().windows():
                window.setSharingType_(1)
            self.wait(0.2)

    def more(self):
        """What a Mac knows about the keyboard, for a failure message."""
        if system.OS != "macOS":
            return ""
        import AppKit
        app, front = AppKit.NSApplication.sharedApplication(), AppKit.NSWorkspace.sharedWorkspace().frontmostApplication()
        return (f" | Ghost active: {app.isActive()}, key window: {app.keyWindow()}, pid {os.getpid()}, "
                f"front app: {front and front.processIdentifier()}, Tk focus: {self.app.root.focus_get()}")

    def assert_readable(self):
        """The dock shows its text, not just an empty panel."""
        if system.OS == "Windows":
            return  # there it is left out of every screenshot
        self.show_everything()
        win = self.dock.content
        x, y = win.winfo_rootx(), win.winfo_rooty()
        seen = system.grab((x, y, x + win.winfo_width(), y + win.winfo_height())).convert("L").getextrema()
        self.assertGreater(seen[1], 150, f"no text in the dock, only {seen}")

    def picture(self, name):
        """Keep a screenshot for a person to look at."""
        folder = os.environ.get("GHOST_PICTURES")
        self.show_everything()
        _, left, top, w, h = system.monitors()[0]
        image = system.grab((left, top, left + w, top + h))
        if folder:
            image.save(os.path.join(folder, f"{system.OS}-{name}.png"))
        return image

    # -- the tests, in order --
    def test_00_allowed(self):
        self.assertEqual(self.problem, "")
        self.assertTrue(self.app.can_stop, "the stop key is not available")
        front = system.foreground()
        self.assertEqual(system.window_pid(front), self.state()["pid"], "the test window is not in front")
        self.assertIn("python", system.window_exe(front))
        self.picture("start")

    def test_01_type(self):
        self.assertEqual(self.ask("type Hello, Ghost #1 caf\u00e9 \u20ac5"), "Typed")
        self.until(lambda: self.state()["text"].startswith("Hello, Ghost #1 caf\u00e9 \u20ac5"), "wrong text")

    def test_02_shortcut(self):
        self.ask("select all")
        self.ask("type Short")
        self.until(lambda: self.state()["text"].strip() == "Short", "select all did not work")
        self.ask("type exactly " + "\n".join(f"Row {i}" for i in range(60)))
        self.ask("press control home" if system.OS != "macOS" else "press command up")
        self.until(lambda: self.state()["scroll"] == 0, "not at the top")

    def test_03_scroll(self):
        self.assertEqual(self.ask("scroll down"), "Scrolled down")
        self.until(lambda: self.state()["scroll"] > 0, "did not scroll")

    def test_04_click(self):
        s = self.state()
        desktop = control.Desktop(threading.Event())
        point = desktop.from_screen(s["x"] + s["w"] // 2, s["y"] + s["h"] // 2)
        desktop.perform("left_click", {"coordinate": point})
        self.until(lambda: self.state()["clicks"] == "single", "click missed")
        self.wait(0.8)
        desktop.perform("double_click", {"coordinate": point})
        self.until(lambda: self.state()["clicks"].endswith("double"), "double click not recognised")
        self.assertEqual(system.window_pid(system.window_at(s["x"] + 5, s["y"] + 5)), self.state()["pid"])

    def test_05_read(self):
        self.assertIn("4821", self.ask("read this window"))
        desktop = control.Desktop(threading.Event())
        rows = []
        reading = threading.Thread(target=lambda: rows.extend(desktop.read_text([]).splitlines()))
        reading.start()  # off the UI thread, as Ghost does it
        self.until(lambda: not reading.is_alive(), "reading the screen did not finish", 40)
        row = next((r for r in rows if "4821" in r), None)
        self.assertTrue(row, f"not in {rows[:30]}")
        x, y = desktop.to_screen(tuple(map(int, row[1:row.index(")")].split(","))))
        s = self.state()
        self.assertTrue(s["x"] < x < s["x"] + s["w"] and s["y"] < y < s["y"] + s["h"], f"{row} is not at {s}")

    def test_06_draw(self):
        s = self.state()
        x, y = s["x"] + 60, s["y"] + s["h"] + 60
        line = [{"kind": "line", "color": "#ff00ff", "width": 16, "text": "",
                 "points": [x - self.app.x0, y - self.app.y0, x + 200 - self.app.x0, y - self.app.y0]},
                {"kind": "text", "color": "#0066ff", "width": 30, "text": "hello!",
                 "points": [x + 100 - self.app.x0, y + 50 - self.app.y0]}]

        def pink():
            r, g, b = system.grab((x + 90, y - 2, x + 94, y + 2)).resize((1, 1)).getpixel((0, 0))
            return r > 180 and g < 110 and b > 180
        self.assertFalse(pink())
        self.app.start_drawing(line)
        self.until(pink, "the drawing is not on screen")
        self.wait(0.5)
        self.picture("drawing")
        # Clicks have to reach the window below the drawing.
        before = self.state()["clicks"]
        system.set_cursor(s["x"] + 30, s["y"] + 20)
        system.button("left", True)
        system.button("left", False)
        self.until(lambda: self.state()["clicks"] != before, "the drawing layer swallowed a click")
        self.app.undo()
        self.until(lambda: not pink(), "undo left the drawing on screen")

    def press(self, letter):
        for name in ("ctrl", "alt"):
            system.key(name, True)
        system.key(letter, True)
        system.key(letter, False)
        for name in ("alt", "ctrl"):
            system.key(name, False)

    def test_07_hotkey_and_type_box(self):
        self.dock.rest()
        self.wait(1)
        self.press("a")
        self.until(lambda: self.dock.kind == "prompt", "the hotkey did not open the type box")
        self.wait(1)
        for c in "what time is it":
            system.char(c)
            self.wait(0.02)
        self.wait(0.3)
        self.picture("typebox")
        self.assert_readable()
        self.assertEqual(self.app.entry.get(), "what time is it", self.more())
        system.key("enter", True)
        system.key("enter", False)
        self.until(lambda: self.note().startswith("It's "), "the request was not answered")
        self.until(lambda: system.window_pid(system.foreground()) == self.state()["pid"], "focus did not go back")
        before = self.state()["text"]
        self.app.get_ready()
        self.assertEqual(self.ask("type back"), "Typed")
        self.until(lambda: self.state()["text"] != before, "the keyboard did not go back to the window")

    def test_07a_settings(self):
        self.dock.rest()  # clicks pass through the note that the last test left
        self.wait(1.2)
        x0, y0, x1, y1 = self.dock.body_box(self.dock.w.target, self.dock.h.target)
        system.set_cursor(self.dock.x + int((x0 + x1) / 2), self.dock.y + int((y0 + y1) / 2))
        self.wait(0.5)
        system.button("right", True)
        self.wait(0.1)
        system.button("right", False)
        self.until(lambda: self.dock.kind == "settings", "a right click did not open the settings")
        panel = self.app.panel
        self.until(lambda: panel.entry, "there is no place for the key")
        self.wait(1.5)
        self.picture("settings")
        control.Desktop(threading.Event()).perform("type", {"text": "not a key"})
        self.until(lambda: panel.entry.get() == "not a key", "typing did not reach the settings")
        find = lambda text, inside: next((w for c in inside.winfo_children() for w in [
            c if c.winfo_class() == "Label" and c.cget("text") == text else find(text, c)] if w), None)
        self.click(find("Sonnet 5.6", panel.frame))
        self.until(lambda: settings.get("model") == "claude-sonnet-5-6", "a click did not choose the model")
        self.assertEqual(panel.entry.get(), "not a key")
        control.Desktop(threading.Event()).perform("key", {"text": "esc"})
        self.until(lambda: self.dock.kind == "rest", "Esc did not close the settings")
        self.until(lambda: system.window_pid(system.foreground()) == self.state()["pid"], "focus did not go back")
        self.assertNotIn("not a key", self.state()["text"])

    def test_08_pen(self):
        self.dock.rest()
        self.wait(0.8)
        s = self.state()
        x, y = s["x"] + 300, s["y"] + s["h"] + 80
        self.press(system.PEN_KEY.lower())
        self.until(lambda: self.app.drawing, "the hotkey did not start the pen")
        self.wait(0.6)
        system.key("5", True)  # blue
        system.key("5", False)
        self.wait(0.3)
        self.assertEqual(self.app.color_i, 4, "the pen does not get the keyboard")
        system.set_cursor(x, y)
        system.button("left", True)
        for i in range(20):
            system.set_cursor(x + i * 5, y)
            self.wait(0.02)
        system.button("left", False)
        self.wait(0.4)
        self.picture("pen")
        r, g, b = system.grab((x + 40, y - 1, x + 43, y + 1)).resize((1, 1)).getpixel((0, 0))
        self.assertTrue(b > 180 and r < 120, f"no blue line there, but {(r, g, b)}")
        system.key("esc", True)
        system.key("esc", False)
        self.until(lambda: not self.app.drawing, "Esc did not leave the pen")
        self.app.clear()
        self.wait(0.5)
        before = self.state()["text"]
        system.char("~")
        self.until(lambda: self.state()["text"] != before or "~" in self.state()["text"],
                   "the keyboard did not go back after the pen")

    def test_08a_click_the_logo(self):
        self.dock.rest()
        self.wait(1.2)
        x0, y0, x1, y1 = self.dock.body_box(self.dock.w.value, self.dock.h.value)
        x, y = int(self.dock.x + (x0 + x1) / 2), int(self.dock.y + (y0 + y1) / 2)
        self.picture("logo")
        box = (x - 30, y - 30, x + 30, y + 30)
        if system.OS != "Windows":  # there it is left out of every screenshot
            self.assertGreater(len(system.grab(box).getcolors(1_000_000)), 10, "the logo is not visible")
        system.set_cursor(x, y)
        self.wait(0.4)
        system.button("left", True)
        self.wait(0.1)
        system.button("left", False)
        self.until(lambda: self.dock.kind == "prompt", "clicking the logo did nothing")
        self.app.close_prompt()
        self.wait(0.8)

    def test_09_stop_key(self):
        self.app.submit("type exactly " + "stop me " * 400)
        self.wait(1)
        self.press("x")
        self.until(lambda: not self.app.task and self.note() == "Stopped", "the stop key did not stop typing", 5)

    def test_10_approval_card(self):
        answers = []
        self.app.get_ready()
        task = self.app.task = ghost.Task(self.app, "", self.app.monitor)
        asking = threading.Thread(target=lambda: answers.append(task.approve("Send the test message?")), daemon=True)
        asking.start()
        self.wait(1.6)
        self.picture("question")
        self.assert_readable()
        yes = self.app.yes
        system.set_cursor(yes.winfo_rootx() + yes.winfo_width() // 2, yes.winfo_rooty() + yes.winfo_height() // 2)
        self.wait(0.3)
        system.button("left", True)
        self.wait(0.1)
        system.button("left", False)
        self.until(lambda: answers == [True], "the Yes button did not answer")
        self.app.task = None
        self.assertEqual(system.window_pid(system.foreground()), self.state()["pid"], "focus did not go back")
        self.dock.rest()

    def click(self, widget):
        system.set_cursor(widget.winfo_rootx() + widget.winfo_width() // 2,
                          widget.winfo_rooty() + widget.winfo_height() // 2)
        self.wait(0.3)
        system.button("left", True)
        self.wait(0.1)
        system.button("left", False)

    def test_10a_longest_approval_card_fits(self):
        self.app.get_ready()
        task = self.app.task = ghost.Task(self.app, "", self.app.monitor)
        detail = "\n".join(f"{i:02} " + "W" * 73 for i in range(14))
        answers = []
        asking = threading.Thread(target=lambda: answers.append(task.approve("Run this command? " + "word " * 36, detail)), daemon=True)
        asking.start()
        self.wait(1.8)
        self.picture("long-question")
        win, dock = self.dock.content, self.dock
        x0, y0, x1, y1 = dock.body_box(dock.w.target, dock.h.target)
        self.assertGreaterEqual(y0, 0, "the card is taller than its window")
        self.assertGreaterEqual(x0, 0, "the card is wider than its window")
        self.assertLessEqual(win.winfo_rootx() + win.winfo_width(), dock.x + x1)
        self.assertGreaterEqual(win.winfo_rooty(), dock.y + y0)
        self.click(self.app.no)
        self.until(lambda: answers == [False], "the No button did not answer")
        self.app.task = None
        self.dock.rest()

    def test_10b_whole_request(self):
        """A scripted Claude: finds the test window behind another one, saves a file and runs a command."""
        from test_ghost import FakeClient, call
        other = subprocess.Popen([sys.executable, "-c", "import tkinter as tk; r = tk.Tk(); r.title('In the way'); "
                                  "r.geometry('500x300+200+200'); r.after(300, lambda: (r.lift(), r.focus_force())); r.mainloop()"])
        self.addCleanup(other.wait)
        self.addCleanup(other.kill)
        self.until(lambda: "In the way" in str(system.windows()), "the second window did not appear")
        self.wait(1)
        if system.OS == "macOS":
            system.focus((other.pid, 0))
            self.wait(1)
        self.assertEqual(system.window_pid(system.foreground()), other.pid)
        if system.OS == "Linux":  # its window managers sometimes ignore the first request
            mine, theirs = (next(w for w, _ in system.windows() if system.window_pid(w) == pid)
                            for pid in (self.state()["pid"], other.pid))
            for i in range(20):
                window = theirs if i % 2 else mine
                system.raise_window(window)
                self.assertEqual(system.foreground(), window, f"window {i} did not come to the front")
        number = next(i for i, (w, _) in enumerate(system.windows()) if system.window_pid(w) == self.state()["pid"])
        file = os.path.join(self.folder.name, "note.txt")
        client = FakeClient([call("list_windows", {}, False), call("use_window", {"number": number, "action": "front"}, False)],
                            [call("run_command", {"command": f"echo hello > '{file}'", "purpose": "Save a greeting",
                                                  "seconds": 30}, False)], "All done")
        make, self.app.make_client = self.app.make_client, lambda: client
        self.addCleanup(setattr, self.app, "make_client", make)
        self.app.get_ready()
        self.app.submit("tidy up my notes for me please")
        self.until(lambda: self.dock.kind == "question", "no approval card for the command", 20)
        self.assertEqual(system.window_pid(system.foreground()), self.state()["pid"], "the window did not come to the front")
        self.assertFalse(os.path.exists(file), "the command ran before the user allowed it")
        self.wait(1.4)
        self.picture("command")
        self.click(self.app.yes)
        self.until(lambda: self.note() == "All done", "the request did not finish", 30)
        self.assertTrue(os.path.exists(file))
        self.assertEqual(self.app.earlier()[-1], ("tidy up my notes for me please", "All done"))
        self.dock.rest()

    def test_10c_pointing_waits_for_the_click(self):
        s, answers = self.state(), []
        x, y = s["x"] + s["w"] // 2, s["y"] + s["h"] // 2
        system.set_cursor(x + 250, y + 200)
        self.app.start_pointing(x, y, "Click here", 20, answers.append)
        self.wait(0.6)
        self.picture("pointing")
        self.assertEqual(answers, [])
        before = self.state()["clicks"]
        system.set_cursor(x, y)
        self.wait(0.2)
        system.button("left", True)
        self.wait(0.15)
        system.button("left", False)
        self.until(lambda: answers == [True], "the click was not noticed")
        self.until(lambda: self.state()["clicks"] != before, "the pointer swallowed the click")

    def test_10d_move_a_window(self):
        window = next(w for w, _ in system.windows() if system.window_pid(w) == self.state()["pid"])
        x0, y0, x1, y1 = system.window_rect(window)
        system.place_window(window, x0 + 60, y0 + 40, x1 - x0, y1 - y0)
        self.until(lambda: abs(system.window_rect(window)[0] - x0 - 60) < 12, "the window did not move")

    def test_11_windows(self):
        width = self.state()["width"]
        self.ask("maximise this window")
        self.until(lambda: self.state()["width"] > width + 100, "did not maximise")
        self.ask("restore this window")
        self.until(lambda: abs(self.state()["width"] - width) < 30, "did not restore")
        self.ask("close this window")
        self.until(lambda: self.target.poll() is not None, "did not close")

    def test_12_apps(self):
        self.assertGreater(len(control.installed_apps()), 0)


if __name__ == "__main__":
    unittest.main()
