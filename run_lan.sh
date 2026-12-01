#!/usr/bin/env bash
# Start the app so OTHER computers on the same network can open it (Linux / macOS).
# Run on ONE computer only:  bash run_lan.sh
set -e
cd "$(dirname "$0")"
[ -d venv ] || python3 -m venv venv
. venv/bin/activate
pip install -q -r requirements.txt
[ -f .env ] || cp .env.example .env
python manage.py migrate
python manage.py shell -c "import sys;from django.contrib.auth import get_user_model as g;sys.exit(0 if g().objects.filter(is_superuser=True).exists() else 1)" \
  || { echo; echo "Create your ADMIN login (used at /admin-portal/login/):"; python manage.py createsuperuser; }

IP="$(hostname -I 2>/dev/null | awk '{print $1}')"
[ -n "$IP" ] || IP="$(ip route get 1.1.1.1 2>/dev/null | awk '{for(i=1;i<=NF;i++) if($i=="src"){print $(i+1); exit}}')"
[ -n "$IP" ] || IP="$(ipconfig getifaddr en0 2>/dev/null || true)"
[ -n "$IP" ] || IP="127.0.0.1"
PORT="${PORT:-8000}"
export SITE_URL="http://$IP:$PORT"      # used in emails and in the QR code of PDF reports

echo
echo "=========================================================="
echo " On THIS computer : http://127.0.0.1:$PORT/"
echo " On OTHER computers (same network), open in a browser:"
echo "   Student site   : http://$IP:$PORT/"
echo "   Admin portal   : http://$IP:$PORT/admin-portal/login/"
echo " Keep this terminal open. Press Ctrl+C to stop."
echo "=========================================================="
echo
python manage.py runserver "0.0.0.0:$PORT"
