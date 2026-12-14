#!/usr/bin/env bash
# Installiert Hauswart auf einem Raspberry Pi (Raspberry Pi OS Bookworm oder neuer).
# Aufruf aus dem Repo-Verzeichnis:  sudo ./scripts/install.sh
set -euo pipefail

APP_DIR=/opt/hauswart
CONF_DIR=/etc/hauswart
DATA_DIR=/var/lib/hauswart
SRC_DIR="$(cd "$(dirname "$0")/.." && pwd)"

if [[ $EUID -ne 0 ]]; then
  echo "Bitte mit sudo ausführen." >&2
  exit 1
fi

# Pi-Modell erkennen: Pi 5 braucht einen anderen NeoPixel-Treiber
MODEL="$(tr -d '\0' < /proc/device-tree/model 2>/dev/null || echo unbekannt)"
EXTRA=pi
if [[ "$MODEL" == *"Raspberry Pi 5"* ]]; then
  EXTRA=pi5
fi
echo "Erkanntes Modell: $MODEL -> Treiberpaket [$EXTRA]"

apt-get update
apt-get install -y python3-venv python3-dev build-essential rsync

mkdir -p "$APP_DIR" "$CONF_DIR" "$DATA_DIR"
rsync -a --delete --exclude venv --exclude .git --exclude data "$SRC_DIR"/ "$APP_DIR"/

python3 -m venv "$APP_DIR/venv"
"$APP_DIR/venv/bin/pip" install --upgrade pip
"$APP_DIR/venv/bin/pip" install "$APP_DIR[$EXTRA]"

if [[ ! -f "$CONF_DIR/config.yaml" ]]; then
  cp "$APP_DIR/config.example.yaml" "$CONF_DIR/config.yaml"
  echo ">>> Bitte $CONF_DIR/config.yaml anpassen (LED-Anzahl, GPIO, IP der Wärmepumpe)."
fi

cp "$APP_DIR/systemd/hauswart.service" /etc/systemd/system/hauswart.service
systemctl daemon-reload
systemctl enable hauswart
systemctl restart hauswart

IP="$(hostname -I | awk '{print $1}')"
echo "Fertig. Weboberfläche: http://$IP:8080"
echo "Logs: journalctl -u hauswart -f"
