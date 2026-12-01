#!/usr/bin/env bash
# One-command local start (Linux / macOS). Run:  bash run_local.sh
set -e
cd "$(dirname "$0")"
[ -d venv ] || python3 -m venv venv
. venv/bin/activate
pip install -q -r requirements.txt
[ -f .env ] || cp .env.example .env
python manage.py migrate
python manage.py shell -c "import sys;from django.contrib.auth import get_user_model as g;sys.exit(0 if g().objects.filter(is_superuser=True).exists() else 1)" \
  || { echo; echo "Create your ADMIN login (used at /admin-portal/login/):"; python manage.py createsuperuser; }
echo
echo "Student site : http://127.0.0.1:8000/"
echo "Admin portal : http://127.0.0.1:8000/admin-portal/login/"
echo "First, in the admin portal open System Settings and paste your Serper API key."
echo
python manage.py runserver
