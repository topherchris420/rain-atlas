"""Hardened defaults for a single customer installation."""

from ipaddress import ip_address

from .config import database, home, limit, load_keys, option, origin_config

BASE_DIR = home()
SIGNER, DATA_KEY, SECRET_KEY = load_keys(BASE_DIR)
PUBLIC_KEY = SIGNER.public_key()
ORIGIN, DOMAIN, HTTPS = origin_config()
DATABASES = {"default": database(BASE_DIR)}

DEBUG = False
ALLOWED_HOSTS = [DOMAIN]
ROOT_URLCONF = "atlas_audit.urls"
WSGI_APPLICATION = "atlas_audit.wsgi.application"
INSTALLED_APPS = [
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "atlas_audit.apps.AuditConfig",
]
MIDDLEWARE = [
    "atlas_audit.middleware.Boundary",
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "atlas_audit.middleware.LoginPolicy",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]
TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "APP_DIRS": True,
        "OPTIONS": {
            "builtins": ["atlas_audit.templatetags.interface"],
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    }
]
USE_TZ = True
TIME_ZONE = "UTC"
LANGUAGE_CODE = "en-us"
LOGIN_URL = "/login/"
APPEND_SLASH = False
AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator", "OPTIONS": {"min_length": 14}},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]
SESSION_COOKIE_AGE = limit("SESSION_SECONDS", 28800, 86400, minimum=300)
SESSION_COOKIE_SECURE = HTTPS
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"
SESSION_COOKIE_NAME = "__Host-atlas-session" if HTTPS else "atlas-session"
CSRF_COOKIE_SECURE = HTTPS
CSRF_COOKIE_HTTPONLY = True
CSRF_COOKIE_SAMESITE = "Lax"
CSRF_COOKIE_NAME = "__Host-atlas-csrf" if HTTPS else "atlas-csrf"
CSRF_FAILURE_VIEW = "atlas_audit.middleware.csrf_failure"
SECURE_REFERRER_POLICY = "same-origin"
SECURE_CROSS_ORIGIN_OPENER_POLICY = "same-origin"
SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_HSTS_SECONDS = 31536000 if HTTPS else 0
SECURE_SSL_REDIRECT = HTTPS
SECURE_REDIRECT_EXEMPT = [r"^health/(live|ready)$"]
TRUSTED_PROXY = option("TRUSTED_PROXY")
if TRUSTED_PROXY:
    # Waitress accepts forwarding headers only from this exact upstream address.
    ip_address(TRUSTED_PROXY)
    if not HTTPS:
        raise ValueError("A trusted proxy requires HTTPS.")
X_FRAME_OPTIONS = "DENY"
DATA_UPLOAD_MAX_MEMORY_SIZE = 9 * 1024 * 1024
DATA_UPLOAD_MAX_NUMBER_FIELDS = 2100
DATA_UPLOAD_MAX_NUMBER_FILES = 3
FILE_UPLOAD_MAX_MEMORY_SIZE = DATA_UPLOAD_MAX_MEMORY_SIZE + 1024
FILE_UPLOAD_PERMISSIONS = 0o600
FILE_UPLOAD_DIRECTORY_PERMISSIONS = 0o700
# Never send Django's default exception emails with request context or cookies.
LOGGING_CONFIG = None
API_RATE = limit("REQUESTS_PER_MINUTE", 120, 6000)
RETENTION_DAYS = limit("RETENTION_DAYS", 365, 3650)
APPROVAL_HOURS = limit("APPROVAL_HOURS", 24, 8760)
LOGIN_MODE = option("LOGIN", "local")
if LOGIN_MODE not in ("local", "oidc", "both"):
    raise ValueError("LOGIN must be local, oidc or both.")
if LOGIN_MODE != "local":
    from .oidc import provider

    OIDC = provider(BASE_DIR, ORIGIN)
else:
    OIDC = None
MESSAGE_STORAGE = "django.contrib.messages.storage.session.SessionStorage"
