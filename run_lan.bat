@echo off
rem Start the app so OTHER computers on the same network can open it (Windows).
rem Run on ONE computer only. After it starts, open http://THIS-COMPUTERS-IP:8000/ on the others.
cd /d %~dp0
if not exist venv python -m venv venv
call venv\Scripts\activate
pip install -q -r requirements.txt
if not exist .env copy .env.example .env
python manage.py migrate
python manage.py shell -c "import sys;from django.contrib.auth import get_user_model as g;sys.exit(0 if g().objects.filter(is_superuser=True).exists() else 1)"
if errorlevel 1 python manage.py createsuperuser
echo.
echo Find this computer's IP address with:  ipconfig   (look for "IPv4 Address")
echo Then on the OTHER computers open: http://THAT-IP:8000/
echo.
python manage.py runserver 0.0.0.0:8000
