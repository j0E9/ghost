#!/bin/bash
# Installs Ghost as a user would, tries the installed app, and removes it again. For GitHub's machines: it changes the system.
set -ex
screen() { xvfb-run -a -s "-screen 0 1600x900x24" dbus-run-session bash -c 'openbox & sleep 2; "$0" --check "$1"' "$@"; }
result=$PWD/check.txt
try() { rm -f "$result"; "$@" "$result" || { cat "$result"; exit 1; }; cat "$result"; }

case "$RUNNER_OS" in
Windows)
    place="$(cygpath "$LOCALAPPDATA")/Programs/Ghost"
    menu="$(cygpath "$APPDATA")/Microsoft/Windows/Start Menu/Programs/Ghost.lnk"
    for time in first update; do  # the second one goes over the first
        MSYS2_ARG_CONV_EXCL='*' ./Ghost-Windows-x64-Setup.exe /VERYSILENT /SUPPRESSMSGBOXES /NORESTART
    done
    test -f "$menu"
    try "$place/Ghost.exe" --check
    MSYS2_ARG_CONV_EXCL='*' "$place/unins000.exe" /VERYSILENT /SUPPRESSMSGBOXES /NORESTART
    for wait in $(seq 30); do test -e "$place/Ghost.exe" || break; sleep 1; done  # it goes on in the background
    test ! -e "$place/Ghost.exe"
    test ! -e "$menu" ;;
macOS)
    hdiutil attach -nobrowse -mountpoint "$PWD/build/mounted" Ghost-macOS-*.dmg
    test -L build/mounted/Applications
    ditto build/mounted/Ghost.app /Applications/Ghost.app
    hdiutil detach build/mounted
    codesign --verify --deep /Applications/Ghost.app
    try /Applications/Ghost.app/Contents/MacOS/Ghost --check
    rm -rf /Applications/Ghost.app ;;
Linux)
    sudo apt-get install -y -q ./Ghost-Linux-x64.deb
    desktop-file-validate /usr/share/applications/ghost-assistant.desktop
    try screen ghost-assistant
    sudo apt-get remove -y -q ghost-assistant
    test ! -e /opt/ghost-assistant
    test ! -e /usr/bin/ghost-assistant

    mkdir -p build/unpacked "build/a home"
    tar -xzf Ghost-Linux-x64.tar.gz -C build/unpacked
    export HOME="$PWD/build/a home"  # with a space in it
    unset XDG_DATA_HOME XDG_CONFIG_HOME
    for time in first update; do build/unpacked/Ghost-Linux-x64/install.sh; done
    desktop-file-validate "$HOME/.local/share/applications/ghost-assistant.desktop"
    try screen "$HOME/.local/bin/ghost-assistant"
    build/unpacked/Ghost-Linux-x64/install.sh --remove
    test ! -e "$HOME/.local/share/ghost-assistant"
    test ! -e "$HOME/.local/bin/ghost-assistant" ;;
esac
