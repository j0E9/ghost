"""
Makes the installer for the system you are on, from the app PyInstaller has put in dist:

    python -m PyInstaller --noconfirm Ghost.spec
    python installers/make.py

Windows  Ghost-Windows-x64-Setup.exe   needs Inno Setup 6 (jrsoftware.org)
macOS    Ghost-macOS-*.dmg
Linux    Ghost-Linux-x64.deb and Ghost-Linux-x64.tar.gz (with install.sh)
"""

import glob
import os
import platform
import re
import shutil
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
NEEDS = "tesseract-ocr, libportaudio2, espeak-ng, cups-client, fonts-dejavu-core, libx11-6"


def number(version):
    """v0.3.0 -> 0.3.0, the only form all systems take."""
    found = re.fullmatch(r"v?(\d+\.\d+\.\d+)", version)
    if not found:
        raise SystemExit(f"{version!r} is not a version like v0.3.0")
    return found[1]


def picture(size, *place):
    from PIL import Image
    path = os.path.join(*place)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    image = Image.open("assets/ghost.png").convert("RGBA").resize((size, size), Image.LANCZOS)
    image.save(path, **({"sizes": [(n, n) for n in (16, 24, 32, 48, 64, 128, 256)]} if path.endswith(".ico") else {}))


def write(text, *place, mode=0o644):
    path = os.path.join(*place)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)
    os.chmod(path, mode)


def windows(version):
    places = [shutil.which("ISCC") or "", *(os.path.join(os.environ.get(root, ""), "Inno Setup 6", "ISCC.exe") for root in
                                             ("ProgramFiles(x86)", "ProgramFiles")),
              os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs", "Inno Setup 6", "ISCC.exe")]
    compiler = next((p for p in places if os.path.isfile(p)), None)
    if not compiler:
        raise SystemExit("Install Inno Setup 6 first: jrsoftware.org/isdl.php")
    picture(256, "build", "ghost.ico")
    subprocess.run([compiler, "/Qp", "installers/windows.iss"], check=True, env={**os.environ, "GHOST_NUMBER": version})
    return ["Ghost-Windows-x64-Setup.exe"]


def mac(version):
    file = f"Ghost-macOS-{'AppleSilicon' if platform.machine() == 'arm64' else 'Intel'}.dmg"
    disk = "build/disk"
    shutil.rmtree(disk, ignore_errors=True)
    os.makedirs(disk)
    subprocess.run(["ditto", "dist/Ghost.app", disk + "/Ghost.app"], check=True)  # keeps the links and the signature
    os.symlink("/Applications", disk + "/Applications")
    subprocess.run(["hdiutil", "create", "-ov", "-volname", "Ghost", "-srcfolder", disk, "-format", "UDZO", file], check=True)
    return [file]


def linux(version):
    root = "build/deb"
    shutil.rmtree(root, ignore_errors=True)
    shutil.copytree("dist/Ghost", root + "/opt/ghost-assistant", symlinks=True)
    os.makedirs(root + "/usr/bin")
    os.symlink("/opt/ghost-assistant/Ghost", root + "/usr/bin/ghost-assistant")
    with open("installers/ghost.desktop", encoding="utf-8") as f:
        entry = f.read()
    write(entry, root, "usr/share/applications/ghost-assistant.desktop")
    picture(256, root, "usr/share/icons/hicolor/256x256/apps/ghost-assistant.png")
    size = sum(os.lstat(p).st_size for p in glob.glob(root + "/**", recursive=True) if os.path.isfile(p)) // 1024
    write(f"Package: ghost-assistant\nVersion: {version}\nArchitecture: amd64\nMaintainer: j0E9 <j0E9@users.noreply.github.com>\n"
          f"Installed-Size: {size}\nDepends: {NEEDS}\nSection: utils\nPriority: optional\nHomepage: https://github.com/j0E9/ghost\n"
          "Description: AI assistant that lives on your desktop\n Ghost sees your screen and works on it when you ask, by typing or"
          " by voice.\n", root, "DEBIAN/control")
    for folder, _, _ in os.walk(root):
        os.chmod(folder, 0o755)
    subprocess.run(["dpkg-deb", "--root-owner-group", "-Zxz", "--build", root, "Ghost-Linux-x64.deb"], check=True)

    bundle = "build/tar/Ghost-Linux-x64"
    shutil.rmtree("build/tar", ignore_errors=True)
    shutil.copytree("dist/Ghost", bundle + "/Ghost", symlinks=True)
    write(entry, bundle, "ghost.desktop")
    picture(256, bundle, "ghost.png")
    with open("installers/install.sh", encoding="utf-8") as f:
        write(f.read(), bundle, "install.sh", mode=0o755)
    subprocess.run(["tar", "-czf", "Ghost-Linux-x64.tar.gz", "-C", "build/tar", "Ghost-Linux-x64"], check=True)
    return ["Ghost-Linux-x64.deb", "Ghost-Linux-x64.tar.gz"]


if __name__ == "__main__":
    os.chdir(ROOT)
    make = {"win32": windows, "darwin": mac}.get(sys.platform, linux)
    for made in make(number(os.environ.get("GHOST_VERSION") or "0.0.0")):
        print(f"{made}: {os.path.getsize(made) / 1e6:.0f} MB")
