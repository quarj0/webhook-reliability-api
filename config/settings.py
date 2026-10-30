import os
from pathlib import Path

from django.core.exceptions import ImproperlyConfigured
from dotenv import load_dotenv
from psycopg import ProgrammingError
from psycopg.conninfo import conninfo_to_dict

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")


def env_bool(name: str, default: bool = False) -> bool:
    value = os.getenv(name)
    if value is None:
        return default

    normalized = value.strip().lower()
    if normalized in {"1", "true", "yes", "on"}:
        return True
    if normalized in {"0", "false", "no", "off"}:
        return False
    raise ImproperlyConfigured(f"{name} must be a boolean value.")




DEBUG = env_bool("DJANGO_DEBUG", True)

SECRET_KEY = os.getenv("DJANGO_SECRET_KEY")
if not SECRET_KEY:
    if DEBUG:
        SECRET_KEY = "dev-only-change-me"
    else:
        raise ImproperlyConfigured("DJANGO_SECRET_KEY is required when DJANGO_DEBUG=0.")
if not DEBUG and (len(SECRET_KEY) < 50 or SECRET_KEY in {"change-me", "dev-only-change-me"}):
    raise ImproperlyConfigured(
        "DJANGO_SECRET_KEY must be a strong, unique value of at least 50 characters in production."
    )

allowed_hosts_value = os.getenv("DJANGO_ALLOWED_HOSTS")
if not allowed_hosts_value:
    if DEBUG:
        allowed_hosts_value = "localhost,127.0.0.1"
    else:
        raise ImproperlyConfigured("DJANGO_ALLOWED_HOSTS is required when DJANGO_DEBUG=0.")
ALLOWED_HOSTS = [host.strip() for host in allowed_hosts_value.split(",") if host.strip()]
if not DEBUG and "*" in ALLOWED_HOSTS:
    raise ImproperlyConfigured("DJANGO_ALLOWED_HOSTS must not contain '*' in production.")

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "rest_framework",
    "drf_spectacular",
    "apps.webhooks",
    "apps.ingress",
    "apps.controlplane",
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
]

ROOT_URLCONF = "config.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ]
        },
    }
]

WSGI_APPLICATION = "config.wsgi.application"

# One database configuration for staging/production: a complete PostgreSQL URI.
# Local development may use SQLite if DATABASE_URL is not configured.
database_url = os.getenv("DATABASE_URL", "").strip()

if database_url:
    if not database_url.startswith(("postgres://", "postgresql://")):
        raise ImproperlyConfigured(
            "DATABASE_URL must be a PostgreSQL URL (postgresql://...)."
        )
    try:
        conninfo = conninfo_to_dict(database_url)
    except (ProgrammingError, ValueError, TypeError):
        # Never include raw URLs in exceptions: they may contain credentials.
        raise ImproperlyConfigured("DATABASE_URL is not a valid PostgreSQL URL.") from None
    if not all(conninfo.get(key) for key in ("dbname", "user", "password", "host")):
        raise ImproperlyConfigured(
            "DATABASE_URL must include database name, username, password, and hostname."
        )

    postgres_options = {
        key: value
        for key, value in conninfo.items()
        if key not in {"dbname", "user", "password", "host", "port"}
    }
    postgres_options.setdefault("sslmode", "prefer" if DEBUG else "require")
    if not DEBUG and postgres_options["sslmode"] not in (
        "require",
        "verify-ca",
        "verify-full",
    ):
        raise ImproperlyConfigured("Production DATABASE_URL must require PostgreSQL TLS.")

    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.postgresql",
            "NAME": conninfo["dbname"],
            "USER": conninfo["user"],
            "PASSWORD": conninfo["password"],
            "HOST": conninfo["host"],
            "PORT": conninfo.get("port", "5432"),
            # Avoid idle database sessions across concurrent Celery greenlets.
            "CONN_MAX_AGE": 0,
            "OPTIONS": postgres_options,
        }
    }
elif DEBUG:
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.sqlite3",
            "NAME": BASE_DIR / "db.sqlite3",
        }
    }
else:
    raise ImproperlyConfigured("DATABASE_URL is required when DJANGO_DEBUG=0.")

# Local tests use in-memory cache; deployed services use private Redis.
if DEBUG:
    CACHES = {
        "default": {
            "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
            "LOCATION": "webhook-reliability-api",
        }
    }
else:
    CACHES = {
        "default": {
            "BACKEND": "django.core.cache.backends.redis.RedisCache",
            "LOCATION": "redis://redis:6379/2",
        }
    }

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]
LANGUAGE_CODE = "en-us"
TIME_ZONE = "UTC"
USE_I18N = True
USE_TZ = True
STATIC_URL = "/static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
STATICFILES_DIRS = [BASE_DIR / "static"]
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {"BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage"},
}
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": [
        "apps.webhooks.authentication.ProjectAPIKeyAuthentication",
    ],
    "DEFAULT_PERMISSION_CLASSES": [
        "rest_framework.permissions.IsAuthenticated",
    ],
    "DEFAULT_RENDERER_CLASSES": ["rest_framework.renderers.JSONRenderer"],
    "DEFAULT_PARSER_CLASSES": ["rest_framework.parsers.JSONParser"],
    "DEFAULT_PAGINATION_CLASS": "apps.webhooks.pagination.APIResultsPagination",
    "DEFAULT_THROTTLE_CLASSES": [
        "apps.webhooks.throttling.ProjectRateThrottle",
    ],
    "DEFAULT_THROTTLE_RATES": {
        "project": "600/min",
        "webhook_ingress": "1000/min",
    },
    "DEFAULT_SCHEMA_CLASS": "drf_spectacular.openapi.AutoSchema",
}

SPECTACULAR_SETTINGS = {
    "TITLE": "Webhook Reliability API",
    "DESCRIPTION": "Durable, signed, retrying webhook delivery for SaaS products.",
    "VERSION": "0.3.0",
    "SERVE_INCLUDE_SCHEMA": False,
    "COMPONENT_SPLIT_REQUEST": True,
    "ENUM_NAME_OVERRIDES": {
        # Different 'provider' fields intentionally have different value sets.
        # Explicit names prevent drf-spectacular's ambiguous Provider*Enum warning.
        "IncomingSourceProviderEnum": [
            ("custom", "Custom HMAC SHA-256"),
            ("paystack", "Paystack HMAC SHA-512"),
            ("github", "GitHub HMAC SHA-256"),
            ("stripe", "Stripe signed timestamp"),
        ],
        "SubscriptionProviderEnum": [
            ("direct", "Direct"),
            ("rapidapi", "RapidAPI"),
            ("manual", "Manual"),
        ],
        "ExternalConsumerProviderEnum": [
            ("rapidapi", "RapidAPI"),
        ],
        "WebhookEventStatusEnum": [
            ("pending", "Pending"),
            ("delivering", "Delivering"),
            ("delivered", "Delivered"),
            ("failed", "Failed"),
        ],
        "SubscriptionStatusEnum": [
            ("active", "Active"),
            ("trialing", "Trialing"),
            ("past_due", "Past due"),
            ("cancelled", "Cancelled"),
            ("inactive", "Inactive"),
        ],
    },
}

# Redis is private infrastructure, configured in Compose (not the secret env).
_redis_base = "redis://localhost:6380" if DEBUG else "redis://redis:6379"
CELERY_BROKER_URL = f"{_redis_base}/0"
CELERY_RESULT_BACKEND = f"{_redis_base}/1"

CELERY_TASK_ACKS_LATE = True
CELERY_TASK_REJECT_ON_WORKER_LOST = True
CELERY_TASK_TRACK_STARTED = True
CELERY_BROKER_CONNECTION_RETRY_ON_STARTUP = True
CELERY_WORKER_PREFETCH_MULTIPLIER = 1

# Reviewed application policy, no environment overrides needed.
WEBHOOK_MAX_ATTEMPTS = 6
WEBHOOK_REQUEST_TIMEOUT_SECONDS = 10.0
WEBHOOK_DELIVERY_LEASE_SECONDS = 60
WEBHOOK_MAX_PAYLOAD_BYTES = 256 * 1024
WEBHOOK_MAX_FANOUT = 25
WEBHOOK_MAX_RESPONSE_BODY_BYTES = 4096
WEBHOOK_EVENT_RETENTION_DAYS = 30
WEBHOOK_RECONCILE_INTERVAL_SECONDS = 60
WEBHOOK_RECONCILE_BATCH_SIZE = 500

CONTROL_TOKEN_TTL_HOURS = 720
CONTROL_DEFAULT_EVENT_QUOTA = 1000
CONTROL_API_KEY_DEFAULT_EXPIRY_DAYS = 90
CONTROL_AUTH_RATE = "20/hour"

# RapidAPI is disabled until explicitly enabled in a reviewed release.
# Its proxy secret is used only if that provider integration is enabled.
RAPIDAPI_ENABLED = False
RAPIDAPI_PROXY_SECRET = os.getenv("RAPIDAPI_PROXY_SECRET", "")
RAPIDAPI_PLAN_EVENT_QUOTAS = {
    "BASIC": 1000,
    "PRO": 10000,
    "ULTRA": 100000,
    "MEGA": 1000000,
    "CUSTOM": None,
}

if WEBHOOK_MAX_ATTEMPTS < 1:
    raise ImproperlyConfigured("WEBHOOK_MAX_ATTEMPTS must be at least 1.")
if WEBHOOK_REQUEST_TIMEOUT_SECONDS <= 0:
    raise ImproperlyConfigured("WEBHOOK_REQUEST_TIMEOUT_SECONDS must be greater than 0.")
if WEBHOOK_DELIVERY_LEASE_SECONDS < 1:
    raise ImproperlyConfigured("WEBHOOK_DELIVERY_LEASE_SECONDS must be at least 1.")
if WEBHOOK_MAX_PAYLOAD_BYTES < 1:
    raise ImproperlyConfigured("WEBHOOK_MAX_PAYLOAD_BYTES must be at least 1.")
if WEBHOOK_MAX_FANOUT < 1 or WEBHOOK_MAX_FANOUT > 100:
    raise ImproperlyConfigured("WEBHOOK_MAX_FANOUT must be between 1 and 100.")
if WEBHOOK_MAX_RESPONSE_BODY_BYTES < 0:
    raise ImproperlyConfigured("WEBHOOK_MAX_RESPONSE_BODY_BYTES cannot be negative.")
if WEBHOOK_EVENT_RETENTION_DAYS < 1:
    raise ImproperlyConfigured("WEBHOOK_EVENT_RETENTION_DAYS must be at least 1.")
if WEBHOOK_RECONCILE_INTERVAL_SECONDS < 10:
    raise ImproperlyConfigured("WEBHOOK_RECONCILE_INTERVAL_SECONDS must be at least 10.")
if WEBHOOK_RECONCILE_BATCH_SIZE < 1:
    raise ImproperlyConfigured("WEBHOOK_RECONCILE_BATCH_SIZE must be at least 1.")
if CELERY_WORKER_PREFETCH_MULTIPLIER < 1:
    raise ImproperlyConfigured("CELERY_WORKER_PREFETCH_MULTIPLIER must be at least 1.")
if CONTROL_TOKEN_TTL_HOURS < 1:
    raise ImproperlyConfigured("CONTROL_TOKEN_TTL_HOURS must be at least 1.")
if CONTROL_API_KEY_DEFAULT_EXPIRY_DAYS < 0:
    raise ImproperlyConfigured("CONTROL_API_KEY_DEFAULT_EXPIRY_DAYS cannot be negative.")
if RAPIDAPI_ENABLED and len(RAPIDAPI_PROXY_SECRET) < 32:
    raise ImproperlyConfigured(
        "RAPIDAPI_PROXY_SECRET must be at least 32 characters when RapidAPI ingress is enabled."
    )

CELERY_BEAT_SCHEDULE = {
    "reconcile-webhook-delivery-queue": {
        "task": "apps.webhooks.tasks.reconcile_delivery_queue",
        "schedule": WEBHOOK_RECONCILE_INTERVAL_SECONDS,
    },
    "verify-delivery-worker-heartbeat": {
        "task": "apps.webhooks.tasks.record_worker_heartbeat",
        "schedule": 60.0,
    },
    "prune-expired-terminal-events": {
        "task": "apps.webhooks.tasks.prune_expired_terminal_events",
        "schedule": 24 * 60 * 60,
    },
}

# Production is behind Coolify. Temporary HTTP-only *.sslip.io hostnames
# are permitted for unauthenticated checks until HTTPS is configured.
_http_only_staging = (
    not DEBUG
    and bool(ALLOWED_HOSTS)
    and all(host.endswith(".sslip.io") for host in ALLOWED_HOSTS)
)
if not DEBUG:
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
SECURE_SSL_REDIRECT = not DEBUG and not _http_only_staging
SESSION_COOKIE_SECURE = not DEBUG
CSRF_COOKIE_SECURE = not DEBUG
SECURE_HSTS_SECONDS = 3600 if SECURE_SSL_REDIRECT else 0
SECURE_HSTS_INCLUDE_SUBDOMAINS = False
SECURE_HSTS_PRELOAD = False

LOG_LEVEL = "INFO"
LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "handlers": {"console": {"class": "logging.StreamHandler"}},
    "root": {"handlers": ["console"], "level": LOG_LEVEL},
}
