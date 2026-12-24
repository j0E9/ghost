"""
files.py - finding, reading, writing, moving and deleting the user's files.

The rules live here, in code, not in the instructions to the AI:
  - Looking around and reading ordinary files is free. Hidden folders, system folders and
    files that look like they hold secrets need the user's OK first.
  - A new document in an ordinary folder is free. Everything else that changes something
    needs an OK, and nothing is ever overwritten or deleted for good: old versions and
    deleted files go to the Recycle Bin or Trash.

`ask(question, detail)` shows the approval card and raises PermissionError on "no".
"""

import fnmatch
import os
import re
import shutil
import tempfile
import time

import system

HOME = os.path.realpath(os.path.expanduser("~"))
BIN = "Trash" if system.OS != "Windows" else "Recycle Bin"
READ_LIMIT = 20_000  # characters handed over at a time
MAX_FOUND, MAX_LISTED = 40, 200

# New files of these kinds are only ever read by other programs, never run.
DOCUMENTS = {".txt", ".md", ".csv", ".tsv", ".json", ".xml", ".yaml", ".yml", ".log", ".ics", ".srt", ".tex"}
# Opening these shows them. Anything else might start a program.
VIEWABLE = DOCUMENTS - {".ics"} | {
    ".pdf", ".rtf", ".doc", ".docx", ".odt", ".xls", ".xlsx", ".ods", ".ppt", ".pptx", ".odp", ".epub",
    ".png", ".jpg", ".jpeg", ".gif", ".bmp", ".webp", ".heic", ".tif", ".tiff",
    ".mp3", ".wav", ".flac", ".m4a", ".ogg", ".mp4", ".mkv", ".mov", ".avi", ".webm", ".glb"}
SECRET = re.compile(r"passw|secret|credential|token|private.?key|wallet|recovery.?(code|key|phrase)|seed.?phrase"
                    r"|^id_(rsa|dsa|ecdsa|ed25519)|\.(pem|key|pfx|p12|kdbx?|ppk|keychain(-db)?|env|ovpn|rdp)$", re.I)
SKIP = {"node_modules", "__pycache__", "site-packages", "venv", "appdata", "library", "$recycle.bin",
        "system volume information"}


# ---- Paths ---------------------------------------------------------------
def resolve(path, follow=True):
    """The real, absolute path meant by '~/x', 'Downloads/x' or a full path.

    `follow=False` keeps a link as itself, for moving or deleting it."""
    path = path.strip()
    if path.startswith(("\\\\", "//")):
        raise ValueError("Network and device paths are not supported")
    first, _, rest = path.replace("\\", "/").partition("/") if os.sep == "\\" else path.partition("/")
    known = {name.lower(): folder for name, folder in system.user_folders().items()}
    if first == "~":
        path = os.path.join(HOME, rest)
        # "~/Documents" may really live somewhere else, such as in OneDrive.
        inner, _, deeper = rest.partition("/")
        if inner.lower() in known and not os.path.exists(os.path.join(HOME, inner)):
            path = os.path.join(known[inner.lower()], deeper)
    elif first.lower() in known:
        path = os.path.join(known[first.lower()], rest)
    if not os.path.isabs(path) or (os.sep == "\\" and not os.path.splitdrive(path)[0]):
        raise ValueError(f"Give a full path, or one that starts with ~ or with {', '.join(system.user_folders())}")
    if ":" in os.path.splitdrive(path)[1] and os.sep == "\\":
        raise ValueError("A file name cannot contain ':'")
    path = os.path.normpath(path)
    if follow or os.path.dirname(path) == path:
        path = os.path.realpath(path)
    else:
        path = os.path.join(os.path.realpath(os.path.dirname(path)), os.path.basename(path))
    if path.startswith("\\\\"):
        raise ValueError("Network and device paths are not supported")
    return path


def inside(path, folder):
    path, folder = os.path.normcase(path), os.path.normcase(folder)
    return path == folder or path.startswith(folder.rstrip(os.sep) + os.sep)


def ordinary(path):
    """Is this a place for the user's own documents, not for the system, apps or hidden settings?"""
    if inside(path, HOME):
        parts = os.path.relpath(path, HOME).split(os.sep)
        if parts[0].lower() in ("appdata", "library"):
            return False
    elif any(inside(path, os.path.realpath(f)) for f in system.user_folders().values()):
        parts = path.split(os.sep)
    else:
        if system.OS == "Windows":
            drive = os.path.splitdrive(path)[0].lower()
            if drive == os.environ.get("SystemDrive", "C:").lower():
                return False
        elif not path.startswith(("/Volumes/", "/media/", "/mnt/", "/run/media/")):
            return False
        parts = path.split(os.sep)
    return not any(p.startswith(".") and p != "." or p.startswith("$") for p in parts)


def private(path):
    """Does reading this need the user's OK?"""
    return not ordinary(path) or any(SECRET.search(part) for part in path.split(os.sep))


def short(path):
    """The path as shown to the user and to Claude."""
    return "~" + path[len(HOME):] if inside(path, HOME) else path


def size(n):
    for unit in ("bytes", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit == "bytes" else f"{n:.1f} {unit}"
        n /= 1024


def describe(path):
    try:
        info = os.stat(path)
    except OSError:
        return short(path)
    when = time.strftime("%Y-%m-%d %H:%M", time.localtime(info.st_mtime))
    return f"{short(path)}{os.sep}  ({when})" if os.path.isdir(path) else f"{short(path)}  ({size(info.st_size)}, {when})"


def protect(path):
    """Never move or delete a whole drive, the home folder, or a main folder such as Documents."""
    main = [HOME, *(os.path.realpath(f) for f in system.user_folders().values())]
    if any(inside(folder, path) for folder in main) or os.path.dirname(path) == path:
        raise ValueError(f"{short(path)} is a main folder of this computer, so I leave it where it is")


# ---- Looking -------------------------------------------------------------
def list_folder(path, ask):
    folder = resolve(path)
    if not os.path.isdir(folder):
        raise ValueError(f"There is no folder {short(folder)}")
    if private(folder):
        ask("Let Ghost look in this folder?", short(folder))
    names = sorted(os.listdir(folder), key=str.lower)
    names = [n for n in names if not n.startswith(".")]
    rows = [describe(os.path.join(folder, n)) for n in names[:MAX_LISTED]]
    if len(names) > MAX_LISTED:
        rows.append(f"... and {len(names) - MAX_LISTED} more")
    return "\n".join(rows) or "The folder is empty"


def find(query, folder, check, seconds=15):
    """Files and folders whose name holds every word of `query`, newest first, described for Claude."""
    found, complete = find_paths(query, folder, check, seconds)
    rows = [describe(path) for path in found[:MAX_FOUND]]
    if len(found) > MAX_FOUND:
        rows.append(f"... and {len(found) - MAX_FOUND} older ones")
    if not complete:
        rows.append("I ran out of time before looking everywhere. Name a folder to search less.")
    return "\n".join(rows) or "Nothing found"


def find_paths(query, folder, check, seconds=15, kinds=None):
    """([path, ...] newest first, whether every folder was searched). `kinds`: file endings to keep."""
    words = query.lower().split()
    if not words:
        raise ValueError("Say what the name contains")
    if folder.strip():
        roots = [resolve(folder)]
        if private(roots[0]):
            raise ValueError("Searching is only for the user's own folders. Use list_folder there")
    else:
        roots = [HOME] + [f for f in map(os.path.realpath, system.user_folders().values()) if not inside(f, HOME)]
    end, found, complete = time.monotonic() + seconds, [], True
    for root in roots:
        for here, folders, files in os.walk(root):
            check()
            if time.monotonic() > end:
                complete = False
                break
            folders[:] = [f for f in folders if not f.startswith((".", "$")) and f.lower() not in SKIP]
            for name in folders + files:
                low = name.lower()
                if kinds is not None and os.path.splitext(low)[1] not in kinds:
                    continue
                if all(fnmatch.fnmatch(low, w) if set(w) & set("*?") else w in low for w in words):
                    path = os.path.join(here, name)
                    try:
                        found.append((os.stat(path).st_mtime, path))
                    except OSError:
                        pass
    found.sort(reverse=True)
    return [path for _, path in found], complete


def read(path, start, ask):
    file = resolve(path)
    if not os.path.isfile(file):
        raise ValueError(f"There is no file {short(file)}")
    if private(file):
        ask("Let Ghost read this file and send it to Claude?", short(file))
    with open(file, "rb") as f:
        head = f.read(4096)
    encoding = ("utf-16" if head.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8-sig")
    if encoding != "utf-16" and b"\0" in head:
        raise ValueError("That is not a text file. Use open_file and look at it on the screen")
    with open(file, encoding=encoding, errors="replace") as f:
        left = max(0, start)
        while left:  # in pieces, so a huge file is never in memory at once
            piece = f.read(min(left, 1_000_000))
            if not piece:
                break
            left -= len(piece)
        text = f.read(READ_LIMIT)
        more = bool(f.read(1))
    if more:
        text += f"\n\n[There is more. Go on with start={max(0, start) + READ_LIMIT}]"
    return text or "Nothing there"


# ---- Changing ------------------------------------------------------------
def write(path, content, mode, ask):
    """mode: 'new', 'append' or 'replace'."""
    file = resolve(path)
    exists = os.path.lexists(file)
    if os.path.isdir(file):
        raise ValueError("That is a folder")
    if mode == "new" and exists:
        raise ValueError("That file already exists. Choose another name, or use append or replace")
    if mode != "new" and not exists:
        raise ValueError(f"There is no file {short(file)}")
    lines = content.count("\n") + 1
    if mode == "append":
        ask(f"Add {lines} lines to the end of this file?", short(file))
    elif mode == "replace":
        ask(f"Replace everything in this file? The old version goes to the {BIN}.", short(file))
    elif private(file) or os.path.splitext(file)[1].lower() not in DOCUMENTS:
        ask("Create this file? It is a program, or in a place that programs use.", short(file))
    if mode == "append":
        with open(file, "a", encoding="utf-8") as f:
            f.write(content)
    elif mode == "new":
        os.makedirs(os.path.dirname(file), exist_ok=True)
        with open(file, "x", encoding="utf-8") as f:  # x: never over a file that has just appeared
            f.write(content)
    else:
        # The new version is safely on the disk before the old one goes.
        handle, fresh = tempfile.mkstemp(dir=os.path.dirname(file), prefix="ghost-", suffix=".tmp")
        try:
            with os.fdopen(handle, "w", encoding="utf-8") as f:
                f.write(content)
            shutil.copymode(file, fresh)
            _to_bin(file)
            os.rename(fresh, file)
        except BaseException:
            if os.path.exists(fresh):
                os.remove(fresh)
            raise
    return f"Saved {short(file)}"


def move(items, copy, ask, check):
    """Move, rename or copy. Shown to the user as one list; never overwrites."""
    if not items:
        raise ValueError("Nothing to move")
    pairs, taken = [], set()
    for item in items:
        source, target = resolve(item["from"], follow=False), resolve(item["to"], follow=False)
        if not os.path.lexists(source):
            raise ValueError(f"There is no {short(source)}")
        if not copy:
            protect(source)
        if os.path.isdir(target):
            target = os.path.join(target, os.path.basename(source))
        if os.path.lexists(target) or os.path.normcase(target) in taken:
            raise ValueError(f"{short(target)} already exists")
        if inside(target, source):
            raise ValueError("A folder cannot go inside itself")
        taken.add(os.path.normcase(target))
        pairs.append((source, target))
    verb = "Copy" if copy else "Move"
    ask(f"{verb} {'this' if len(pairs) == 1 else f'these {len(pairs)}'}?",
        "\n".join(f"{short(a)} -> {short(b)}" for a, b in pairs))
    for done, (source, target) in enumerate(pairs):
        check()
        try:
            if os.path.lexists(target):
                raise OSError(f"{short(target)} already exists")
            os.makedirs(os.path.dirname(target), exist_ok=True)
            if not copy:
                shutil.move(source, target)
            elif os.path.isdir(source) and not os.path.islink(source):
                shutil.copytree(source, target, symlinks=True)
            else:
                shutil.copy2(source, target, follow_symlinks=False)
        except OSError as e:
            raise OSError(f"Stopped after {done} of {len(pairs)}: {e}") from e
    return f"{'Copied' if copy else 'Moved'} {len(pairs)}"


def _to_bin(path):
    from send2trash import send2trash
    send2trash(path)


def delete(paths, ask, check):
    targets = [resolve(p, follow=False) for p in paths]
    if not targets:
        raise ValueError("Nothing to delete")
    for target in targets:
        protect(target)
        if not os.path.lexists(target):
            raise ValueError(f"There is no {short(target)}")
    ask(f"Move {'this' if len(targets) == 1 else f'these {len(targets)}'} to the {BIN}?",
        "\n".join(short(t) + (os.sep if os.path.isdir(t) else "") for t in targets))
    for done, target in enumerate(targets):
        check()
        try:
            _to_bin(target)
        except OSError as e:
            raise OSError(f"Stopped after {done} of {len(targets)}: {e}") from e
    return f"Moved {len(targets)} to the {BIN}"


def open_file(path, ask):
    file = resolve(path)
    if not os.path.exists(file):
        raise ValueError(f"There is no {short(file)}")
    kind = os.path.splitext(file)[1].lower()
    plain = not kind if os.path.isdir(file) else kind in VIEWABLE  # on a Mac, apps are folders with an ending
    if private(file) or not plain:
        ask("Open this? It may start a program.", short(file))
    system.open_path(file)
    return f"Opened {short(file)}"
