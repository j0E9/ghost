#!/bin/sh
# Installs Ghost for you alone, on any Linux with X11. No administrator needed.
#   ./install.sh            install or update
#   ./install.sh --remove   take it away again; your settings stay
set -e
here=$(cd "$(dirname "$0")" && pwd)
data=${XDG_DATA_HOME:-$HOME/.local/share}
place=$data/ghost-assistant
entry=$data/applications/ghost-assistant.desktop
picture=$data/icons/hicolor/256x256/apps/ghost-assistant.png
command=$HOME/.local/bin/ghost-assistant

if [ "$1" = "--remove" ]; then
    rm -rf "$place"
    rm -f "$entry" "$picture" "$command"
    echo "Ghost is gone. Your settings are still in ${XDG_CONFIG_HOME:-$HOME/.config}/ghost"
    exit
fi

mkdir -p "$data/applications" "$(dirname "$picture")" "$HOME/.local/bin"
rm -rf "$place.new"
cp -R "$here/Ghost" "$place.new"  # complete before the old one goes
rm -rf "$place"
mv "$place.new" "$place"
cp "$here/ghost.png" "$picture"
ln -sf "$place/Ghost" "$command"
sed "s|^Exec=.*|Exec=\"$place/Ghost\"|" "$here/ghost.desktop" > "$entry"
echo "Ghost is installed. Start it from your applications menu, or with $command"

missing=
command -v tesseract > /dev/null || missing="$missing tesseract (reads your screen)"
command -v espeak-ng > /dev/null || command -v espeak > /dev/null || missing="$missing espeak-ng (its voice)"
if [ -n "$missing" ]; then
    echo "Install these with your package manager too:$missing"
fi
