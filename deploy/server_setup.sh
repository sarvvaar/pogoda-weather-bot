#!/usr/bin/env bash
# Serverda ishga tushadi (deploy.sh o'zi chaqiradi).
# Python muhitini tayyorlaydi va botni systemd xizmati sifatida yoqadi.
set -euo pipefail

APP_DIR="$HOME/pogoda"
cd "$APP_DIR"

if ! command -v python3 >/dev/null || ! python3 -m venv --help >/dev/null 2>&1 \
   || ! dpkg -s python3-venv >/dev/null 2>&1; then
  echo ">> Python o'rnatilmoqda..."
  sudo apt-get update -qq
  sudo DEBIAN_FRONTEND=noninteractive apt-get install -y -qq python3 python3-venv tzdata
fi

if [ ! -d venv ]; then
  echo ">> Virtual muhit yaratilmoqda..."
  python3 -m venv venv
fi
echo ">> Kutubxonalar o'rnatilmoqda..."
venv/bin/pip install -q --upgrade pip
venv/bin/pip install -q -r requirements.txt

chmod 600 .env

echo ">> Xizmat sozlanmoqda..."
sed "s|__USER__|$USER|g; s|__DIR__|$APP_DIR|g" deploy/pogoda.service \
  | sudo tee /etc/systemd/system/pogoda.service >/dev/null
sudo systemctl daemon-reload
sudo systemctl enable pogoda >/dev/null 2>&1
sudo systemctl restart pogoda

sleep 3
if systemctl is-active --quiet pogoda; then
  echo ">> ✅ Bot ishlayapti!"
else
  echo ">> ❌ Bot ishga tushmadi. Oxirgi loglar:"
  sudo journalctl -u pogoda -n 30 --no-pager
  exit 1
fi
