#!/bin/bash
# Installa il ponte stampante comande del Black-Out sul Raspberry (non tocca la playlist VLC)
set -e
cd "$(dirname "$0")"
if grep -q SCRIVI_QUI config.json; then echo "Prima scrivi la password in config.json:  nano config.json"; exit 1; fi
sudo mkdir -p /opt/blackout-stampa
sudo cp blackout-stampa.py config.json /opt/blackout-stampa/
sudo chmod 600 /opt/blackout-stampa/config.json
if command -v systemctl >/dev/null 2>&1 && [ -d /run/systemd/system ]; then
sudo tee /etc/systemd/system/blackout-stampa.service >/dev/null <<UNIT
[Unit]
Description=Black-Out stampante comande
After=network-online.target
Wants=network-online.target

[Service]
ExecStart=/usr/bin/python3 /opt/blackout-stampa/blackout-stampa.py
Restart=always
RestartSec=10

[Install]
WantedBy=multi-user.target
UNIT
  sudo systemctl daemon-reload
  sudo systemctl enable --now blackout-stampa
  LOG="journalctl -u blackout-stampa -f"
else
  # Raspbian vecchio senza systemd: avvio con init.d, come la playlist
sudo tee /etc/init.d/blackout-stampa >/dev/null <<'INIT'
#!/bin/sh
### BEGIN INIT INFO
# Provides:          blackout-stampa
# Required-Start:    $network $remote_fs
# Required-Stop:     $network $remote_fs
# Default-Start:     2 3 4 5
# Default-Stop:      0 1 6
# Short-Description: Black-Out stampante comande
### END INIT INFO
case "$1" in
  start) (while true; do /usr/bin/python3 /opt/blackout-stampa/blackout-stampa.py >>/var/log/blackout-stampa.log 2>&1; sleep 10; done) & ;;
  stop) pkill -f blackout-stampa.py; pkill -f "while true; do /usr/bin/python3 /opt/blackout-stampa" ;;
  restart) $0 stop; sleep 1; $0 start ;;
esac
exit 0
INIT
  sudo chmod +x /etc/init.d/blackout-stampa
  sudo update-rc.d blackout-stampa defaults
  sudo /etc/init.d/blackout-stampa start
  LOG="tail -f /var/log/blackout-stampa.log"
fi
echo "Stampo una comanda di prova..."
python3 /opt/blackout-stampa/blackout-stampa.py test || echo "ATTENZIONE: la stampante non risponde. Controlla che sia accesa e in rete."
echo "Fatto. Per vedere cosa fa:  $LOG"
