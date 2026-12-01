@echo off
rem One-command local start (Windows). Double-click or run: run_local.bat
cd /d %~dp0
if not exist venv python -m venv venv
call venv\Scripts\activate
pip install -q -r requirements.txt
if not exist .env copy .env.example .env
python manage.py migrate
python manage.py shell -c "import sys;from django.contrib.auth import get_user_model as g;sys.exit(0 if g().objects.filter(is_superuser=True).exists() else 1)"
if errorlevel 1 python manage.py createsuperuser
echo.
echo Student site : http://127.0.0.1:8000/
echo Admin portal : http://127.0.0.1:8000/admin-portal/login/
echo First, in the admin portal open System Settings and paste your Serper API key.
echo.
python manage.py runserver
