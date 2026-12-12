#!/bin/sh
# SPDX-License-Identifier: GPL-3.0-or-later
# autorip installieren (Ubuntu/Debian): Pakete, systemd-Benutzerdienst, Startmenü-Eintrag.
# Aufruf aus dem Projektordner:  ./install.sh
set -eu
APPDIR=$(cd "$(dirname "$0")" && pwd)
PYTHON=/usr/bin/python3

if [ "${1:-}" != "--no-apt" ]; then
    echo "==> Pakete installieren (sudo)"
    sudo apt-get install -y cdparanoia lame eject gvfs-backends libnotify-bin fonts-dejavu-core \
        python3-libdiscid python3-musicbrainzngs python3-mutagen python3-pil python3-requests
fi

echo "==> systemd-Benutzerdienst einrichten"
mkdir -p "$HOME/.config/systemd/user"
sed -e "s|@APPDIR@|$APPDIR|g" -e "s|@PYTHON@|$PYTHON|g" "$APPDIR/contrib/autorip.service" \
    > "$HOME/.config/systemd/user/autorip.service"
systemctl --user daemon-reload
systemctl --user enable --now autorip.service

echo "==> Startmenü-Eintrag"
mkdir -p "$HOME/.local/share/applications"
cp "$APPDIR/contrib/autorip.desktop" "$HOME/.local/share/applications/autorip.desktop"

echo
echo "Fertig. Web-Oberfläche: http://127.0.0.1:8765/"
echo "Unter 'Einstellungen' Musikordner und (optional) Netzlaufwerk eintragen."
