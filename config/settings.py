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


def env_optional_int(name: str, default: int | None = None) -> int | None:
    value = os.getenv(name)
    if value is None or not value.strip():
        return default
    try:
        parsed = int(value)
    except ValueError as exc:
        raise ImproperlyConfigured(f"{name} must be an integer or blank.") from exc
    if parsed < 0:
        raise ImproperlyConfigured(f"{name} cannot be negative.")
    return parsed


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
        "DIRS": [],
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

# Prefer one complete PostgreSQL URL from Supabase. Keep the existing
# individual POSTGRES_* settings as a backward-compatible fallback.
database_url = os.getenv("DATABASE_URL", "").strip()
postgres_host = os.getenv("POSTGRES_HOST")

if database_url:
    if not database_url.startswith(("postgres://", "postgresql://")):
        raise ImproperlyConfigured(
            "DATABASE_URL must be a PostgreSQL URL (postgresql://...)."
        )
    try:
        conninfo = conninfo_to_dict(database_url)
    except (ProgrammingError, ValueError, TypeError):
        # Suppress the underlying parsing exception because it could contain
        # the original URL and therefore database credentials.
        raise ImproperlyConfigured("DATABASE_URL is not a valid PostgreSQL URL.") from None
    if not all(conninfo.get(key) for key in ("dbname", "user", "password", "host")):
        raise ImproperlyConfigured(
            "DATABASE_URL must include database name, username, password, and hostname."
        )

    # Preserve supported libpq query-string options (including sslmode).
    postgres_options = {
        key: value
        for key, value in conninfo.items()
        if key not in {"dbname", "user", "password", "host", "port"}
    }
    postgres_options.setdefault(
        "sslmode", os.getenv("POSTGRES_SSLMODE") or ("prefer" if DEBUG else "require")
    )
    if not DEBUG and postgres_options["sslmode"] not in ("require", "verify-ca", "verify-full"):
        raise ImproperlyConfigured("Production DATABASE_URL must require PostgreSQL TLS.")

    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.postgresql",
            "NAME": conninfo["dbname"],
            "USER": conninfo["user"],
            "PASSWORD": conninfo["password"],
            "HOST": conninfo["host"],
            "PORT": conninfo.get("port", "5432"),
            "CONN_MAX_AGE": int(os.getenv("POSTGRES_CONN_MAX_AGE", "60")),
            "OPTIONS": postgres_options,
        }
    }
elif postgres_host:
    postgres_options = {}
    postgres_sslmode = os.getenv("POSTGRES_SSLMODE")
    if postgres_sslmode:
        postgres_options["sslmode"] = postgres_sslmode
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.postgresql",
            "NAME": os.getenv("POSTGRES_DB", "webhooks"),
            "USER": os.getenv("POSTGRES_USER", "webhooks"),
            "PASSWORD": os.getenv("POSTGRES_PASSWORD", "webhooks"),
            "HOST": postgres_host,
            "PORT": os.getenv("POSTGRES_PORT", "5432"),
            "CONN_MAX_AGE": int(os.getenv("POSTGRES_CONN_MAX_AGE", "60")),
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
    raise ImproperlyConfigured(
        "Set DATABASE_URL or all POSTGRES_HOST, POSTGRES_DB, "
        "POSTGRES_USER and POSTGRES_PASSWORD for production."
    )

if not DEBUG and not database_url:
    required_postgres_settings = (
        "POSTGRES_HOST", "POSTGRES_DB", "POSTGRES_USER", "POSTGRES_PASSWORD"
    )
    missing_postgres_settings = [
        name for name in required_postgres_settings if not os.getenv(name)
    ]
    if missing_postgres_settings:
        raise ImproperlyConfigured(
            "Missing required production PostgreSQL settings: "
            + ", ".join(missing_postgres_settings)
        )

CACHE_URL = os.getenv("CACHE_URL")
if CACHE_URL:
    CACHES = {
        "default": {
            "BACKEND": "django.core.cache.backends.redis.RedisCache",
            "LOCATION": CACHE_URL,
        }
    }
elif DEBUG:
    CACHES = {
        "default": {
            "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
            "LOCATION": "webhook-reliability-api",
        }
    }
else:
    raise ImproperlyConfigured("CACHE_URL is required when DJANGO_DEBUG=0.")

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
        "project": os.getenv("WEBHOOK_API_RATE", "600/min"),
        "webhook_ingress": os.getenv("WEBHOOK_INGEST_RATE", "1000/min"),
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

broker_url = os.getenv("CELERY_BROKER_URL")
result_backend = os.getenv("CELERY_RESULT_BACKEND")
if DEBUG:
    CELERY_BROKER_URL = broker_url or "redis://localhost:6379/0"
    CELERY_RESULT_BACKEND = result_backend or "redis://localhost:6379/1"
else:
    if not broker_url:
        raise ImproperlyConfigured("CELERY_BROKER_URL is required when DJANGO_DEBUG=0.")
    if not result_backend:
        raise ImproperlyConfigured("CELERY_RESULT_BACKEND is required when DJANGO_DEBUG=0.")
    CELERY_BROKER_URL = broker_url
    CELERY_RESULT_BACKEND = result_backend

CELERY_TASK_ACKS_LATE = True
CELERY_TASK_REJECT_ON_WORKER_LOST = True
CELERY_TASK_TRACK_STARTED = True
CELERY_BROKER_CONNECTION_RETRY_ON_STARTUP = True
CELERY_WORKER_PREFETCH_MULTIPLIER = int(os.getenv("CELERY_WORKER_PREFETCH_MULTIPLIER", "1"))

WEBHOOK_MAX_ATTEMPTS = int(os.getenv("WEBHOOK_MAX_ATTEMPTS", "6"))
WEBHOOK_REQUEST_TIMEOUT_SECONDS = float(os.getenv("WEBHOOK_REQUEST_TIMEOUT_SECONDS", "10"))
WEBHOOK_DELIVERY_LEASE_SECONDS = int(os.getenv("WEBHOOK_DELIVERY_LEASE_SECONDS", "60"))
WEBHOOK_MAX_PAYLOAD_BYTES = int(os.getenv("WEBHOOK_MAX_PAYLOAD_BYTES", str(256 * 1024)))
WEBHOOK_MAX_FANOUT = int(os.getenv("WEBHOOK_MAX_FANOUT", "25"))
WEBHOOK_MAX_RESPONSE_BODY_BYTES = int(os.getenv("WEBHOOK_MAX_RESPONSE_BODY_BYTES", "4096"))
WEBHOOK_EVENT_RETENTION_DAYS = int(os.getenv("WEBHOOK_EVENT_RETENTION_DAYS", "30"))
WEBHOOK_RECONCILE_INTERVAL_SECONDS = int(os.getenv("WEBHOOK_RECONCILE_INTERVAL_SECONDS", "60"))
WEBHOOK_RECONCILE_BATCH_SIZE = int(os.getenv("WEBHOOK_RECONCILE_BATCH_SIZE", "500"))

CONTROL_TOKEN_TTL_HOURS = int(os.getenv("CONTROL_TOKEN_TTL_HOURS", "720"))
CONTROL_DEFAULT_EVENT_QUOTA = env_optional_int("CONTROL_DEFAULT_EVENT_QUOTA", 1000)
CONTROL_API_KEY_DEFAULT_EXPIRY_DAYS = int(
    os.getenv("CONTROL_API_KEY_DEFAULT_EXPIRY_DAYS", "90")
)
CONTROL_AUTH_RATE = os.getenv("CONTROL_AUTH_RATE", "20/hour")

RAPIDAPI_ENABLED = env_bool("RAPIDAPI_ENABLED", False)
RAPIDAPI_PROXY_SECRET = os.getenv("RAPIDAPI_PROXY_SECRET", "")
RAPIDAPI_PLAN_EVENT_QUOTAS = {
    "BASIC": env_optional_int("RAPIDAPI_BASIC_EVENT_QUOTA", 1000),
    "PRO": env_optional_int("RAPIDAPI_PRO_EVENT_QUOTA", 10000),
    "ULTRA": env_optional_int("RAPIDAPI_ULTRA_EVENT_QUOTA", 100000),
    "MEGA": env_optional_int("RAPIDAPI_MEGA_EVENT_QUOTA", 1000000),
    "CUSTOM": env_optional_int("RAPIDAPI_CUSTOM_EVENT_QUOTA", None),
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

if env_bool("DJANGO_TRUST_PROXY_SSL_HEADER"):
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
SECURE_SSL_REDIRECT = env_bool("DJANGO_SECURE_SSL_REDIRECT")
SESSION_COOKIE_SECURE = env_bool("DJANGO_SESSION_COOKIE_SECURE")
CSRF_COOKIE_SECURE = env_bool("DJANGO_CSRF_COOKIE_SECURE")
SECURE_HSTS_SECONDS = int(os.getenv("DJANGO_SECURE_HSTS_SECONDS", "0"))
SECURE_HSTS_INCLUDE_SUBDOMAINS = env_bool("DJANGO_SECURE_HSTS_INCLUDE_SUBDOMAINS")
SECURE_HSTS_PRELOAD = env_bool("DJANGO_SECURE_HSTS_PRELOAD")

LOG_LEVEL = os.getenv("LOG_LEVEL", "INFO")
LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "handlers": {"console": {"class": "logging.StreamHandler"}},
    "root": {"handlers": ["console"], "level": LOG_LEVEL},
}
