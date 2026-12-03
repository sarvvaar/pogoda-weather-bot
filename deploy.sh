#!/usr/bin/env bash
# Botni Oracle serverga yuklaydi va ishga tushiradi.
# Ishlatish:  ./deploy.sh <server_IP>        (birinchi marta)
#             ./deploy.sh                    (keyingi safar, IP eslab qolinadi)
set -euo pipefail
cd "$(dirname "$0")"

KEY="$HOME/.ssh/oracle_bot"
IP_FILE=".server_ip"

if [ $# -ge 1 ]; then
  echo "$1" > "$IP_FILE"
fi
if [ ! -f "$IP_FILE" ]; then
  echo "Server IP manzilini bering:  ./deploy.sh 123.45.67.89"
  exit 1
fi
HOST="ubuntu@$(cat "$IP_FILE")"
SSH=(ssh -i "$KEY" -o StrictHostKeyChecking=accept-new)

echo ">> Fayllar serverga yuklanmoqda ($HOST)..."
# subs.json va places.json faqat serverda hali yo'q bo'lsa yuklanadi,
# aks holda serverdagi obunalar ustidan yozib yuborilmaydi.
rsync -az -e "${SSH[*]}" \
  --exclude '__pycache__' --exclude 'venv' --exclude '*.tmp' \
  --exclude 'log.txt' --exclude '.server_ip' \
  --exclude 'subs.json' --exclude 'places.json' \
  ./ "$HOST:pogoda/"
for f in subs.json places.json; do
  if [ -f "$f" ]; then
    rsync -az --ignore-existing -e "${SSH[*]}" "$f" "$HOST:pogoda/$f"
  fi
done

echo ">> Server sozlanmoqda..."
"${SSH[@]}" "$HOST" "bash pogoda/deploy/server_setup.sh"

echo
echo "Foydali buyruqlar:"
echo "  Loglarni ko'rish:   ${SSH[*]} $HOST 'journalctl -u pogoda -f'"
echo "  Qayta ishga tushirish: ${SSH[*]} $HOST 'sudo systemctl restart pogoda'"
