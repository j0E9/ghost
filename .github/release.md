Ready-to-run Ghost, no Python needed. This is an early version.

| Your computer | File |
|---|---|
| Windows 10 or 11 | `Ghost-Windows-x64.zip`: unpack it and start `Ghost.exe` in the folder |
| Mac with an M chip | `Ghost-macOS-AppleSilicon.dmg`: drag Ghost to Applications |
| Mac with an Intel chip | `Ghost-macOS-Intel.dmg`: drag Ghost to Applications |
| Linux (X11) | `Ghost-Linux-x64.tar.gz`: unpack it and start `Ghost/Ghost` |

**The apps are not signed**, so your system warns you the first time. On Windows choose More info > Run anyway. On a Mac try to
open it once, then allow it in System Settings > Privacy & Security. `SHA256SUMS.txt` lets you check your download.

**First steps:** right-click the Ghost logo at the bottom of the screen. Under Claude, add your API key. Under Voice, download the
speech model (484 MB) if you want to talk to it. The built-in commands work without either.

**On a Mac**, allow Accessibility, Screen Recording and Microphone for Ghost, then start it again.
**On Linux**, install what it uses: `sudo apt install tesseract-ocr libportaudio2 espeak-ng cups-client`.
