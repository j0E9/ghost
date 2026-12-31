Installers for Ghost, no Python needed. This is an early version.

| Your computer | File |
|---|---|
| Windows 10 or 11 | `Ghost-Windows-x64-Setup.exe`: open it and follow the steps |
| Mac with an M chip | `Ghost-macOS-AppleSilicon.dmg`: drag Ghost to Applications |
| Mac with an Intel chip | `Ghost-macOS-Intel.dmg`: drag Ghost to Applications |
| Ubuntu, Debian, Mint (X11) | `Ghost-Linux-x64.deb`: open it, or `sudo apt install ./Ghost-Linux-x64.deb` |
| Other Linux (X11) | `Ghost-Linux-x64.tar.gz`: unpack it and run `./install.sh` in the folder |
| Windows, without installing | `Ghost-Windows-x64.zip`: unpack it and start `Ghost.exe` in the folder |

**The apps are not signed**, so your system warns you the first time. On Windows choose More info > Run anyway. On a Mac try to
open it once, then allow it in System Settings > Privacy & Security. `SHA256SUMS.txt` lets you check your download.

**First steps:** right-click the Ghost logo at the bottom of the screen. Under Claude, add your API key. Under Voice, download the
speech model (484 MB) if you want to talk to it. The built-in commands work without either.

**On a Mac**, allow Accessibility, Screen Recording and Microphone for Ghost, then start it again.
**On Linux**, the `.deb` brings what Ghost uses. Elsewhere, install Tesseract, PortAudio and eSpeak NG with your package manager.

**To update**, close Ghost (Ctrl+Alt+Q) and install the new version over the old one. **To remove it**, use Settings > Apps on Windows,
`sudo apt remove ghost-assistant`, or `./install.sh --remove`; on a Mac, move Ghost to the Trash. Your settings stay.
