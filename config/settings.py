import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent


def _load_env_file(path):
    """Tiny .env reader (no extra package). Real environment variables always win over the file."""
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        os.environ.setdefault(key.strip(), value)


_load_env_file(BASE_DIR / ".env")
SECRET_KEY = os.environ.get("DJANGO_SECRET_KEY", "dev-insecure-change-me")
DEBUG = os.environ.get("DJANGO_DEBUG", "1") == "1"
ALLOWED_HOSTS = os.environ.get("ALLOWED_HOSTS", "*").split(",")
CSRF_TRUSTED_ORIGINS = [o for o in os.environ.get("CSRF_TRUSTED_ORIGINS", "").split(",") if o]

# NOTE: django.contrib.admin is intentionally NOT installed. The admin UI is the custom `adminportal` app.
INSTALLED_APPS = [
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "accounts",
    "checker",
    "adminportal",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "adminportal.middleware.AdminPortalGuardMiddleware",
]

ROOT_URLCONF = "config.urls"
WSGI_APPLICATION = "config.wsgi.application"
AUTH_USER_MODEL = "accounts.User"

TEMPLATES = [{
    "BACKEND": "django.template.backends.django.DjangoTemplates",
    "DIRS": [],
    "APP_DIRS": True,
    "OPTIONS": {"context_processors": [
        "django.template.context_processors.debug",
        "django.template.context_processors.request",
        "django.contrib.auth.context_processors.auth",
        "django.contrib.messages.context_processors.messages",
        "adminportal.context.admin_counts",
    ]},
}]

if os.environ.get("DB_NAME"):
    DATABASES = {"default": {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": os.environ["DB_NAME"], "USER": os.environ.get("DB_USER", ""),
        "PASSWORD": os.environ.get("DB_PASSWORD", ""), "HOST": os.environ.get("DB_HOST", "localhost"),
        "PORT": os.environ.get("DB_PORT", "5432"),
    }}
else:
    DATABASES = {"default": {"ENGINE": "django.db.backends.sqlite3", "NAME": BASE_DIR / "db.sqlite3",
                             "OPTIONS": {"timeout": 30}}}   # wait instead of "database is locked" when scans run in the background

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator", "OPTIONS": {"min_length": 8}},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
]

LANGUAGE_CODE = "en"
TIME_ZONE = "Asia/Kolkata"
USE_I18N = True
USE_TZ = True

STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {"BACKEND": "whitenoise.storage.CompressedStaticFilesStorage"},
}
MEDIA_URL = "/private-media/"
MEDIA_ROOT = BASE_DIR / "media"
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
DATA_UPLOAD_MAX_MEMORY_SIZE = 12 * 1024 * 1024

LOGIN_URL = "login"
LOGIN_REDIRECT_URL = "dashboard"
LOGOUT_REDIRECT_URL = "login"
ADMIN_PORTAL_LOGIN_URL = "/admin-portal/login/"

APP_BUILD = "2026-11-11.13"   # shown at the bottom of the admin menu so you can tell which version is running
SITE_URL = os.environ.get("SITE_URL", "http://127.0.0.1:8000")
INSTITUTION_NAME = os.environ.get("INSTITUTION_NAME", "Your Institution Name")

# Email: the address + passcode are normally entered in Admin Panel -> System Settings -> Email.
# DatabaseEmailBackend reads them at send time (no restart). EMAIL_HOST_USER / EMAIL_HOST_PASSWORD
# in .env are only a fallback. A "console" backend in an old .env is ignored on purpose, because
# it silently prints mail to the log instead of sending it.
_env_backend = os.environ.get("EMAIL_BACKEND", "")
EMAIL_BACKEND = _env_backend if _env_backend and "console" not in _env_backend \
    else "checker.email_backend.DatabaseEmailBackend"
EMAIL_HOST = os.environ.get("EMAIL_HOST", "smtp.gmail.com")
EMAIL_PORT = int(os.environ.get("EMAIL_PORT", "587"))
EMAIL_HOST_USER = os.environ.get("EMAIL_HOST_USER", "")
EMAIL_HOST_PASSWORD = os.environ.get("EMAIL_HOST_PASSWORD", "")
EMAIL_USE_TLS = True
DEFAULT_FROM_EMAIL = os.environ.get("DEFAULT_FROM_EMAIL", "PlagCheck Pro <no-reply@localhost>")
EMAIL_FROM_NAME = os.environ.get("EMAIL_FROM_NAME", "PlagCheck Pro")
# Send mail in a background thread so a slow / blocked mail server never makes a page or a scan wait.
EMAIL_ASYNC = os.environ.get("EMAIL_ASYNC", "1") == "1"
# Local use without a worker: run each scan in a background thread so the upload page returns at once.
SCAN_THREAD = os.environ.get("SCAN_THREAD", "1") == "1"
SEND_PASSWORD_IN_WELCOME_EMAIL = os.environ.get("SEND_PASSWORD_IN_WELCOME_EMAIL", "1") == "1"

# "celery": dispatch scans to a Celery worker (needs Redis running) - for a VPS/Docker deployment.
# "cron": never touch Celery/Redis at all. Uploads are saved as "queued" and a scheduled command
#         (manage.py process_scan_queue) picks them up. Use this on shared hosting with no Redis/root.
SCAN_BACKEND = os.environ.get("SCAN_BACKEND", "celery")

CELERY_BROKER_URL = os.environ.get("REDIS_URL", "redis://localhost:6379/0")
CELERY_RESULT_BACKEND = CELERY_BROKER_URL
CELERY_TASK_ALWAYS_EAGER = os.environ.get("CELERY_EAGER", "1" if DEBUG else "0") == "1"
CELERY_TASK_TIME_LIMIT = 60 * 30

LOGGING = {"version": 1, "disable_existing_loggers": False,
           "handlers": {"console": {"class": "logging.StreamHandler"}},
           "root": {"handlers": ["console"], "level": "INFO"}}
