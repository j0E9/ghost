# How PyInstaller packs Ghost:  python -m PyInstaller --noconfirm Ghost.spec
# The result is dist/Ghost (a folder with the program), and dist/Ghost.app on a Mac.
import os
import sys

from PyInstaller.utils.hooks import collect_data_files, collect_submodules

version = os.environ.get("GHOST_VERSION", "0.0.0").lstrip("v")
# Pillow asks for its link to Tk only when the first picture is shown, which PyInstaller cannot see.
hidden = collect_submodules("keyring.backends") + ["PIL._tkinter_finder"]
if sys.platform == "win32":
    hidden += collect_submodules("winrt")

a = Analysis(
    ["launch.py"],
    datas=collect_data_files("faster_whisper"),
    hiddenimports=hidden,
    excludes=["pytest", "matplotlib", "IPython", "PyInstaller"],
)
program = EXE(
    PYZ(a.pure), a.scripts, [],
    exclude_binaries=True,
    name="Ghost",
    icon="assets/ghost.png",
    console=False,
)
folder = COLLECT(program, a.binaries, a.datas, name="Ghost")
if sys.platform == "darwin":
    BUNDLE(
        folder,
        name="Ghost.app",
        icon="assets/ghost.png",
        bundle_identifier="io.github.j0e9.ghost",
        version=version,
        info_plist={
            "LSUIElement": True,  # no icon in the Dock
            "LSMinimumSystemVersion": "13.0",
            "NSHighResolutionCapable": True,
            "NSMicrophoneUsageDescription": "Ghost listens for \u201cHey Ghost\u201d. Speech is turned into text on this Mac.",
            "NSAppleEventsUsageDescription": "Ghost uses this to control volume, music and windows when you ask.",
        },
    )
