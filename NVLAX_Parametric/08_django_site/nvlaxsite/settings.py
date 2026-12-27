"""Django settings for the NVLAX Parametric Tracking site (IIS + Windows SSO).

Secrets and machine-specific values go in nvlaxsite/local_settings.py (git-ignored),
which is imported last and overrides everything here.

Access model (deny by default):
  * IIS Windows Authentication identifies the user (REMOTE_USER).
  * NVLAX["ACCESS"] decides the role: owner / viewer / none (403).
  * Phase 1: IDSID allow-list only (AGS_ENFORCE = False).
  * Phase 2: set AGS_ENFORCE = True and AGS_GROUPS = [<confirmed AD group names>].
"""
import os
from pathlib import Path

from django.core.exceptions import ImproperlyConfigured

BASE_DIR = Path(__file__).resolve().parent.parent


def _env_list(name, default=""):
    return [v.strip() for v in os.environ.get(name, default).split(",") if v.strip()]


# Local workstation testing only. NEVER set on the IIS server.
LOCAL_DEV = os.environ.get("NVLAX_LOCAL", "0") == "1"

DEBUG = False
SECRET_KEY = os.environ.get("NVLAX_SECRET_KEY", "")
if LOCAL_DEV and not SECRET_KEY:
    SECRET_KEY = "local-dev-only-not-a-secret"

ALLOWED_HOSTS = _env_list(
    "NVLAX_ALLOWED_HOSTS",
    "binsplit-parametric.intel.com,nvlax-parametric.intel.com,localhost,127.0.0.1",
)

INSTALLED_APPS = [
    "django.contrib.contenttypes",
    "django.contrib.staticfiles",
    "portal",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "portal.middleware.AccessMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "nvlaxsite.urls"
WSGI_APPLICATION = "nvlaxsite.wsgi.application"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {"context_processors": ["django.template.context_processors.request"]},
    },
]

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": os.environ.get("NVLAX_DB_PATH", str(BASE_DIR / "db.sqlite3")),
    }
}
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# No Django auth/session/admin: identity comes from IIS on every request, so there is
# no user table to keep in sync and no last_login write in the request path.

STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "static"

# ---- Security hardening (skill: "Security Hardening") ------------------------------
SECURE_SSL_REDIRECT = not LOCAL_DEV
CSRF_COOKIE_SECURE = not LOCAL_DEV
CSRF_COOKIE_HTTPONLY = False  # the page JS reads it to send X-CSRFToken
CSRF_COOKIE_SAMESITE = "Lax"
X_FRAME_OPTIONS = "DENY"
SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_REFERRER_POLICY = "same-origin"
DATA_UPLOAD_MAX_MEMORY_SIZE = 64 * 1024

# ---- NVLAX specific -----------------------------------------------------------------
NVLAX = {
    # Server mode: folder holding CURRENT.json + releases\<id>\ written by tools/publish_to_site.py
    # (e.g. D:\WebSites\<site>\data). Empty = "live" mode that reads the two R: paths below.
    "DATA_ROOT": os.environ.get("NVLAX_DATA_ROOT", ""),
    # Shown on the access-denied page as the "contact the owner" mailto link.
    "CONTACT_EMAIL": os.environ.get("NVLAX_CONTACT_EMAIL", "hodayah.hadar.markovits@intel.com"),
    # Live mode only. Parquet store written by weekly_parquet_store.py: <root>/parquet/TP=<tp>/data.parquet
    "PARQUET_ROOT": os.environ.get(
        "NVLAX_PARQUET_ROOT", r"R:\Products\NVL\NVL-AX\Weekly data pull\Parquet_store"
    ),
    # Folder written by build_daily_report.py (LATEST html + PPT-enabled\ variant)
    "PUBLISHED_DIR": os.environ.get(
        "NVLAX_PUBLISHED_DIR", r"R:\Products\NVL\NVL-AX\Parametric tools automation\Published"
    ),
    "LATEST_NAME": "NVLAX_Parametric_Tracking_LATEST.html",
    "ACCESS": {
        "OWNERS": _env_list("NVLAX_OWNERS", "hmarkovi"),   # edit comments, PPT variant
        # Members (transitive, live AD lookup) of these distribution lists are owners.
        "OWNER_LISTS": _env_list("NVLAX_OWNER_LISTS", "mpe.cdg.idc.pbs@intel.com"),
        "VIEWERS": _env_list("NVLAX_VIEWERS", ""),         # read-only IDSIDs
        # Phase 2 (AGS). Names are AD group CNs, NOT the AGS display names - confirm them
        # with the AGS owner before enabling.
        "AGS_ENFORCE": False,
        "AGS_GROUPS": [],
        "AGS_CACHE_SECONDS": 900,
    },
    "LIMITS": {"PAGE_SIZE_MAX": 500, "SCATTER_MAX_POINTS": 5000, "UNIT_COLUMNS_MAX": 20},
}

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "handlers": {"console": {"class": "logging.StreamHandler"}},
    "loggers": {"portal": {"handlers": ["console"], "level": "INFO"}},
}

try:
    from .local_settings import *  # noqa: F401,F403
except ImportError:
    pass

if not SECRET_KEY:
    raise ImproperlyConfigured("Set SECRET_KEY in nvlaxsite/local_settings.py or NVLAX_SECRET_KEY.")
