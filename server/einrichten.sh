#!/bin/bash
# BERLIN-RADAR: richtet den Mitleser auf dem Server ein. Kann gefahrlos mehrmals gestartet werden.
set -e
echo "== 1/4 Programme installieren (dauert 1-2 Minuten) =="
sudo apt-get update -qq
sudo DEBIAN_FRONTEND=noninteractive apt-get install -y -qq git python3-websockets >/dev/null

echo "== 2/4 Projekt holen =="
if [ -d "$HOME/berlin-radar/.git" ]; then
  git -C "$HOME/berlin-radar" pull -q --ff-only
else
  git clone -q --depth 1 https://github.com/VSteinert/Berlin-Radar.git "$HOME/berlin-radar"
fi

echo "== 3/4 Schluessel fuer GitHub anlegen =="
mkdir -p "$HOME/.ssh" && chmod 700 "$HOME/.ssh"
[ -f "$HOME/.ssh/radar_deploy" ] || ssh-keygen -q -t ed25519 -N "" -C "berlin-radar-mitleser" -f "$HOME/.ssh/radar_deploy"

echo "== 4/4 Dauerbetrieb einschalten =="
sudo tee /etc/systemd/system/mitleser.service >/dev/null <<UNIT
[Unit]
Description=Berlin-Radar Mitleser (Bluesky-Strom)
After=network-online.target
Wants=network-online.target

[Service]
User=$USER
WorkingDirectory=$HOME
ExecStart=/usr/bin/python3 $HOME/berlin-radar/server/mitleser.py
Restart=always
RestartSec=10
MemoryMax=600M

[Install]
WantedBy=multi-user.target
UNIT
sudo systemctl daemon-reload
sudo systemctl enable -q mitleser
sudo systemctl restart mitleser
sleep 4

echo
echo "================ FERTIG ================"
echo "Der Mitleser laeuft: $(systemctl is-active mitleser)"
echo
echo "Diese eine Zeile bitte kopieren und bei GitHub als Deploy key eintragen:"
echo
cat "$HOME/.ssh/radar_deploy.pub"
echo
echo "========================================"
