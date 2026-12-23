"""
shell.py - runs one command (PowerShell on Windows, bash elsewhere) and says how the computer is doing.

run() does not ask anybody. The agent shows the whole command to the user first, every time.
"""

import os
import subprocess
import tempfile
import time

import psutil

import system

SHOWN = 10_000  # characters of output handed over
TOO_MUCH = 20_000_000  # bytes of output before the command is ended


def _end(process):
    """End the command and everything it started."""
    try:
        family = [*psutil.Process(process.pid).children(recursive=True), psutil.Process(process.pid)]
    except psutil.NoSuchProcess:
        return
    for member in family:
        try:
            member.kill()
        except psutil.Error:
            pass
    process.wait(5)


def run(command, seconds, check):
    """Run a command line. Returns what it printed; `check` raises to stop it."""
    return program(system.shell_command(command), seconds, check)


def program(arguments, seconds, check):
    """Run a program without a window or a keyboard, and end it together with everything it started."""
    seconds = max(1, min(int(seconds), 600))
    # Ghost's own sign-in is none of the command's business.
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("ANTHROPIC_")}
    # A file rather than a pipe: an app started by the command would keep a pipe open.
    with tempfile.TemporaryFile() as output:
        process = subprocess.Popen(arguments, stdin=subprocess.DEVNULL, stdout=output,
                                   stderr=subprocess.STDOUT, cwd=os.path.expanduser("~"), env=env,
                                   **system.QUIET)
        note, end = "", time.monotonic() + seconds
        try:
            while process.poll() is None:
                check()
                if time.monotonic() > end:
                    note = f"Ended after {seconds} seconds without finishing."
                elif os.fstat(output.fileno()).st_size > TOO_MUCH:
                    note = "Ended because it printed far too much."
                if note:
                    break
                time.sleep(0.05)
        finally:
            if process.poll() is None:
                _end(process)
        length = os.fstat(output.fileno()).st_size
        output.seek(max(0, length - SHOWN * 4))
        text = output.read().decode("utf-8", "replace").replace("\r\n", "\n").strip()
    if len(text) > SHOWN:
        text = "[start left out]\n" + text[-SHOWN:]
    return "\n".join(filter(None, [text or "(printed nothing)", note or f"Exit code {process.returncode}"]))


def status():
    """Battery, memory, disks and the busiest programs, as text."""
    gb = 1024 ** 3
    memory = psutil.virtual_memory()
    rows = [f"System: {system.OS}, up {(time.time() - psutil.boot_time()) / 3600:.1f} hours",
            f"Processor: {psutil.cpu_percent(0.5):.0f}% busy, {psutil.cpu_count()} threads",
            f"Memory: {memory.percent:.0f}% used, {memory.available / gb:.1f} of {memory.total / gb:.1f} GB free"]
    battery = getattr(psutil, "sensors_battery", lambda: None)()
    if battery:
        rows.append(f"Battery: {battery.percent:.0f}%, {'plugged in' if battery.power_plugged else 'not plugged in'}")
    for disk in psutil.disk_partitions(all=False):
        try:
            use = psutil.disk_usage(disk.mountpoint)
        except OSError:  # an empty card reader, for example
            continue
        rows.append(f"Disk {disk.mountpoint}: {use.free / gb:.0f} of {use.total / gb:.0f} GB free")
    programs = {}
    for process in psutil.process_iter(["name", "memory_info"]):
        if process.info["name"] and process.info["memory_info"]:
            name = process.info["name"]
            programs[name] = programs.get(name, 0) + process.info["memory_info"].rss
    top = sorted(programs.items(), key=lambda p: -p[1])[:8]
    rows.append("Most memory: " + ", ".join(f"{name} {used / gb:.1f} GB" for name, used in top))
    rows += [f"{name} folder: {folder}" for name, folder in system.user_folders().items()]
    return "\n".join(rows)
