import base64
import binascii
import math
import os
from pathlib import Path
from uuid import UUID

from celery.schedules import crontab
from django.core.exceptions import ImproperlyConfigured
from dotenv import load_dotenv

from .billing_catalog import catalog_defaults, verify_revised_staging_catalog
from .db_url import parse_postgres_url
from .testing_workspace_settings import workspace_configuration

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")


def env_bool(name: str, default: bool = False) -> bool:
    """Strict boolean parser: blank security flags are configuration errors."""
    value = os.getenv(name)
    if value is None:
        return default

    normalized = value.strip().lower()
    if normalized in {"1", "true", "yes", "on"}:
        return True
    if normalized in {"0", "false", "no", "off"}:
        return False
    raise ImproperlyConfigured(f"{name} must be a boolean value.")


def env_optional_bool(name: str, default: bool = False) -> bool:
    """Blank is allowed only for opt-in, non-security deployment features."""
    if not os.getenv(name, "").strip():
        return default
    return env_bool(name, default)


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


def env_optional_float(name: str, default: float) -> float:
    value = os.getenv(name)
    if value is None or not value.strip():
        return default
    try:
        parsed = float(value)
    except ValueError as exc:
        raise ImproperlyConfigured(f"{name} must be a finite number or blank.") from exc
    if not math.isfinite(parsed):
        raise ImproperlyConfigured(f"{name} must be a finite number or blank.")
    return parsed


def env_optional_text(name: str, default: str) -> str:
    return os.getenv(name, "").strip() or default


DEBUG = env_bool("DJANGO_DEBUG", True)

HOOKSTRIDE_OPS_ACCESS_ISSUER = os.getenv("HOOKSTRIDE_OPS_ACCESS_ISSUER", "").strip().rstrip("/")
HOOKSTRIDE_OPS_ACCESS_AUD = os.getenv("HOOKSTRIDE_OPS_ACCESS_AUD", "").strip()
HOOKSTRIDE_OPS_OPERATOR_EMAILS = frozenset(
    email.strip().casefold()
    for email in os.getenv("HOOKSTRIDE_OPS_OPERATOR_EMAILS", "").split(",")
    if email.strip()
)
try:
    HOOKSTRIDE_OPS_TEST_WORKSPACE_IDS = frozenset(
        UUID(value.strip())
        for value in os.getenv("HOOKSTRIDE_OPS_TEST_WORKSPACE_IDS", "").split(",")
        if value.strip()
    )
except ValueError:
    # A typo in optional reporting configuration should only disable reports.
    HOOKSTRIDE_OPS_TEST_WORKSPACE_IDS = None

SECRET_KEY = os.getenv("DJANGO_SECRET_KEY")
if not SECRET_KEY:
    if DEBUG:
        SECRET_KEY = "dev-only-change-me"
    else:
        raise ImproperlyConfigured("DJANGO_SECRET_KEY is required when DJANGO_DEBUG=0.")
if not DEBUG and (
    len(SECRET_KEY) < 50 or SECRET_KEY in {"change-me", "dev-only-change-me"}
):
    raise ImproperlyConfigured(
        "DJANGO_SECRET_KEY must be a strong, unique value of at least 50 characters in production."
    )

allowed_hosts_value = os.getenv("DJANGO_ALLOWED_HOSTS")
if not allowed_hosts_value:
    if DEBUG:
        allowed_hosts_value = "localhost,127.0.0.1"
    else:
        raise ImproperlyConfigured(
            "DJANGO_ALLOWED_HOSTS is required when DJANGO_DEBUG=0."
        )
ALLOWED_HOSTS = [
    host.strip() for host in allowed_hosts_value.split(",") if host.strip()
]
if not DEBUG and "*" in ALLOWED_HOSTS:
    raise ImproperlyConfigured(
        "DJANGO_ALLOWED_HOSTS must not contain '*' in production."
    )

# Testing, including its scheduled cleanup, is standard on the verified
# deployment. These are derived runtime facts, not independently set flags.
TESTING_WORKSPACE_STAGING = workspace_configuration(hosts=ALLOWED_HOSTS)
TESTING_WORKSPACE_SIMULATION_ENABLED = TESTING_WORKSPACE_STAGING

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
    "apps.controlplane",
    "apps.security",
    "apps.workspaces",
    "apps.console",
    "apps.projects",
    "apps.api_keys",
    "apps.destinations",
    "apps.events",
    "apps.alerts",
    "apps.billing",
    "apps.ingress",
    "apps.support",
    "apps.customer_portal",
    "apps.operator_dashboard",
]

# A dedicated frontend attestation key; never reuse the cookie encryption key.
HOOKSTRIDE_LOGIN_METADATA_SECRET = os.getenv("HOOKSTRIDE_LOGIN_METADATA_SECRET", "")

# Exact trusted reverse-proxy peers and upstream proxy ranges only. Empty
# means forwarded headers never select the client address. See the edge runbook.
TRUSTED_PROXY_CIDRS = [
    value.strip() for value in os.getenv("TRUSTED_PROXY_CIDRS", "").split(",") if value.strip()
]

MIDDLEWARE = [
    "apps.security.client_ip.TrustedClientIPMiddleware",
    "apps.customer_portal.domain_edge.PortalEdgeBoundary",
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "apps.controlplane.middleware.PrivilegedMFAMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

# Temporary compatibility for existing clients during the control v2 rollout.
# Disable at deployment startup after the dashboard and CLI have migrated.
CONTROL_V1_COMPAT_ENABLED = env_bool("HOOKSTRIDE_CONTROL_V1_COMPAT_ENABLED", True)
# Retire legacy public execution only after the Go cutover and drain are verified.
LEGACY_WEBHOOK_API_ENABLED = env_bool("HOOKSTRIDE_LEGACY_WEBHOOK_API_ENABLED", True)

ROOT_URLCONF = (
    "config.api_urls" if env_bool("HOOKSTRIDE_API_DEV", False) else "config.urls"
)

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

# Backend beta uses only a private, Docker-network PostgreSQL service.
# This mode is deliberately opt-in and rejects external DATABASE_URL values:
# never connect a disposable beta backend to a production Neon database.
API_DEV = env_bool("HOOKSTRIDE_API_DEV", False)
database_url = os.getenv("DATABASE_URL", "").strip()
postgres_host = os.getenv("POSTGRES_HOST", "").strip()
if API_DEV:
    if database_url:
        raise ImproperlyConfigured("HOOKSTRIDE_API_DEV cannot use DATABASE_URL.")
    if postgres_host != "postgres":
        raise ImproperlyConfigured(
            "HOOKSTRIDE_API_DEV requires the private Compose postgres service."
        )
    docker_password = os.getenv("POSTGRES_PASSWORD", "")
    if len(docker_password) < 16:
        raise ImproperlyConfigured(
            "POSTGRES_PASSWORD must contain at least 16 characters in API dev."
        )
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.postgresql",
            "NAME": "hookstride_dev",
            "USER": "hookstride_dev",
            "PASSWORD": docker_password,
            "HOST": "postgres",
            "PORT": 5432,
            "CONN_MAX_AGE": env_optional_int("POSTGRES_CONN_MAX_AGE", 60),
            # Postgres is only accessible on this application's Docker network.
            "OPTIONS": {"sslmode": "disable"},
        }
    }
elif database_url:
    DATABASES = {
        "default": parse_postgres_url(
            database_url,
            conn_max_age=env_optional_int("POSTGRES_CONN_MAX_AGE", 60),
            require_ssl=not DEBUG,
            connect_hostaddr=os.getenv("POSTGRES_CONNECT_HOSTADDR", "").strip(),
            connect_port=os.getenv("POSTGRES_CONNECT_PORT", "").strip(),
        )
    }
elif DEBUG and postgres_host:
    local_options = {}
    if os.getenv("POSTGRES_SSLMODE"):
        local_options["sslmode"] = os.environ["POSTGRES_SSLMODE"]
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.postgresql",
            "NAME": os.getenv("POSTGRES_DB", "webhooks"),
            "USER": os.getenv("POSTGRES_USER", "webhooks"),
            "PASSWORD": os.getenv("POSTGRES_PASSWORD", "webhooks"),
            "HOST": postgres_host,
            "PORT": os.getenv("POSTGRES_PORT", "5432"),
            "CONN_MAX_AGE": int(os.getenv("POSTGRES_CONN_MAX_AGE", "60")),
            "OPTIONS": local_options,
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
        "DATABASE_URL is required in production; refusing to fall back to SQLite."
    )

# Production Compose provides a private Redis service on its own network.
# Nonsecret Redis connection addresses are defaults, not Coolify secrets.
CACHE_URL = os.getenv("CACHE_URL") or ("redis://redis:6379/2" if not DEBUG else "")
if CACHE_URL:
    CACHES = {
        "default": {
            "BACKEND": "django.core.cache.backends.redis.RedisCache",
            "LOCATION": CACHE_URL,
        }
    }
else:
    CACHES = {
        "default": {
            "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
            "LOCATION": "webhook-reliability-api",
        }
    }

# A stalled Redis connection must not stop the independent recovery loop.
CACHES["delivery_recovery"] = dict(CACHES["default"])
if CACHE_URL:
    CACHES["delivery_recovery"]["OPTIONS"] = {
        "socket_connect_timeout": 3,
        "socket_timeout": 3,
    }

AUTH_PASSWORD_VALIDATORS = [
    {
        "NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"
    },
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
# Hashed static assets are enforced in production. In local development
# and the SQLite test suite, use source static files without a collectstatic
# manifest so tests can render the dashboard/docs directly from app assets.
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {
        "BACKEND": (
            "django.contrib.staticfiles.storage.StaticFilesStorage"
            if DEBUG
            else "whitenoise.storage.CompressedManifestStaticFilesStorage"
        )
    },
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
        "project": env_optional_text("WEBHOOK_API_RATE", "600/min"),
        "webhook_ingress": env_optional_text("WEBHOOK_INGEST_RATE", "300/min"),
        "webhook_ingress_ip": env_optional_text("WEBHOOK_INGEST_IP_RATE", "1200/min"),
        "webhook_registration": env_optional_text(
            "WEBHOOK_REGISTRATION_RATE", "120/min"
        ),
        "mfa_rotation": "5/hour",
        "account_erasure": "20/hour",
        "account_email_change": "10/hour",
        "account_email_change_read": "120/min",
    },
    "DEFAULT_SCHEMA_CLASS": "drf_spectacular.openapi.AutoSchema",
}

_legacy_ingress_provider_choices = [
    ("custom", "Custom HMAC SHA-256"),
    ("paystack", "Paystack HMAC SHA-512"),
    ("github", "GitHub HMAC SHA-256"),
    ("stripe", "Stripe signed timestamp"),
    ("shopify", "Shopify HMAC SHA-256"),
]

SPECTACULAR_SETTINGS = {
    "TITLE": "Hookstride API",
    "DESCRIPTION": "Durable, signed, retrying webhook delivery for SaaS products.",
    "VERSION": "0.3.0",
    "SERVE_INCLUDE_SCHEMA": False,
    "PREPROCESSING_HOOKS": ["config.control_urls.exclude_legacy_control_schema"],
    "COMPONENT_SPLIT_REQUEST": True,
    "APPEND_COMPONENTS": {
        "securitySchemes": {
            "portalBearer": {
                "type": "http",
                "scheme": "bearer",
                "description": "Short-lived customer portal grant; configured Origin required.",
            },
        },
    },
    "ENUM_NAME_OVERRIDES": {
        # The same plan/feature sets appear at several points in quote receipts.
        "BillingResourcePlanEnum": ["free", "flex", "team"],
        "PaidSecurityPlanEnum": ["flex", "team"],
        "CommercialEnterpriseFeatureEnum": ["mtls", "saml_sso"],
        # Isolated Testing metadata protocols have a distinct local API enum.
        "SigningProtocolEnum": [
            ("hookstride_hmac", "Hookstride HMAC SHA-256"),
            ("standard_webhooks", "Standard Webhooks"),
        ],
        "TestingSigningProtocolEnum": [("legacy", "legacy"), ("standard", "standard")],
        # Explicit enum names avoid collisions between unrelated "provider" fields.
        # Keep these labels aligned with the corresponding model TextChoices.
        "IncomingSourceProviderEnum": _legacy_ingress_provider_choices,
        "ManagedIncomingSourceProviderEnum": [
            *_legacy_ingress_provider_choices,
            ("checkout", "Checkout.com"),
            ("sumsub", "Sumsub"),
            ("standard_webhooks", "Standard Webhooks"),
            ("gitbucket", "GitBucket"),
            ("medusa_cloud", "Medusa Cloud"),
        ],
        "SubscriptionProviderEnum": [
            ("direct", "Direct"),
            ("rapidapi", "RapidAPI"),
            ("jojapi", "JoJ API"),
            ("manual", "Manual"),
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

# All production services share the private Redis container. Override
# these URLs only for a different (e.g. managed) Redis deployment.
_redis_host = "localhost" if DEBUG else "redis"
CELERY_BROKER_URL = os.getenv("CELERY_BROKER_URL") or f"redis://{_redis_host}:6379/0"
CELERY_RESULT_BACKEND = (
    os.getenv("CELERY_RESULT_BACKEND") or f"redis://{_redis_host}:6379/1"
)

CELERY_TASK_ACKS_LATE = True
CELERY_TASK_REJECT_ON_WORKER_LOST = True
CELERY_TASK_TRACK_STARTED = True
CELERY_BROKER_CONNECTION_RETRY_ON_STARTUP = True
CELERY_WORKER_PREFETCH_MULTIPLIER = env_optional_int(
    "CELERY_WORKER_PREFETCH_MULTIPLIER", 1
)

WEBHOOK_MAX_ATTEMPTS = env_optional_int("WEBHOOK_MAX_ATTEMPTS", 6)
WEBHOOK_REQUEST_TIMEOUT_SECONDS = env_optional_float(
    "WEBHOOK_REQUEST_TIMEOUT_SECONDS", 10.0
)
WEBHOOK_DELIVERY_LEASE_SECONDS = env_optional_int("WEBHOOK_DELIVERY_LEASE_SECONDS", 60)
WEBHOOK_MAX_PAYLOAD_BYTES = env_optional_int("WEBHOOK_MAX_PAYLOAD_BYTES", 256 * 1024)
WEBHOOK_MAX_RESPONSE_BODY_BYTES = env_optional_int(
    "WEBHOOK_MAX_RESPONSE_BODY_BYTES", 4096
)
WEBHOOK_EVENT_RETENTION_DAYS = env_optional_int("WEBHOOK_EVENT_RETENTION_DAYS", 30)
WEBHOOK_FREE_LOG_RETENTION_DAYS = env_optional_int("WEBHOOK_FREE_LOG_RETENTION_DAYS", 7)
WEBHOOK_TEAM_LOG_RETENTION_DAYS = env_optional_int("WEBHOOK_TEAM_LOG_RETENTION_DAYS", 90)
WEBHOOK_OUTBOUND_RECEIPT_RETENTION_DAYS = env_optional_int(
    "WEBHOOK_OUTBOUND_RECEIPT_RETENTION_DAYS", 365
)
WEBHOOK_RECONCILE_INTERVAL_SECONDS = env_optional_int(
    "WEBHOOK_RECONCILE_INTERVAL_SECONDS", 60
)
WEBHOOK_RECONCILE_BATCH_SIZE = env_optional_int("WEBHOOK_RECONCILE_BATCH_SIZE", 500)
WEBHOOK_INDEPENDENT_RECOVERY = env_optional_bool("WEBHOOK_INDEPENDENT_RECOVERY", False)
WEBHOOK_RECOVERY_POLL_SECONDS = env_optional_int("WEBHOOK_RECOVERY_POLL_SECONDS", 5)

CONTROL_TOKEN_TTL_HOURS = env_optional_int("CONTROL_TOKEN_TTL_HOURS", 720)
HOOKSTRIDE_FRONTEND_ORIGIN = os.getenv("HOOKSTRIDE_FRONTEND_ORIGIN", "").rstrip("/")
# Customer portal hosting infrastructure; not workspace feature flags.
HOOKSTRIDE_PORTAL_DOMAIN_TARGET = os.getenv("HOOKSTRIDE_PORTAL_DOMAIN_TARGET", "")
HOOKSTRIDE_PORTAL_EDGE_HMAC_KEY = os.getenv("HOOKSTRIDE_PORTAL_EDGE_HMAC_KEY", "")
HOOKSTRIDE_BACKUP_PASSKEY_RECOVERY_ENABLED = env_bool(
    "HOOKSTRIDE_BACKUP_PASSKEY_RECOVERY_ENABLED", False,
)
# Pinned HTTPS origin (never derive an ACS from an untrusted Host header).
HOOKSTRIDE_SAML_SP_ORIGIN = os.getenv("HOOKSTRIDE_SAML_SP_ORIGIN", "").rstrip("/")
PAYSTACK_SECRET_KEY = os.getenv("PAYSTACK_SECRET_KEY", "")
HOOKSTRIDE_BILLING_DEV_SANDBOX_CATALOG = env_optional_bool(
    "HOOKSTRIDE_BILLING_DEV_SANDBOX_CATALOG", False,
)
if HOOKSTRIDE_BILLING_DEV_SANDBOX_CATALOG:
    verify_revised_staging_catalog(
        allowed_hosts=ALLOWED_HOSTS,
        frontend_origin=HOOKSTRIDE_FRONTEND_ORIGIN,
        paystack_key=PAYSTACK_SECRET_KEY,
        override=bool(os.getenv("BILLING_PLANS_JSON", "").strip()),
    )
_catalog_default_quota, HOOKSTRIDE_DIRECT_PLANS = catalog_defaults(
    revised=HOOKSTRIDE_BILLING_DEV_SANDBOX_CATALOG,
)
CONTROL_DEFAULT_EVENT_QUOTA = env_optional_int(
    "CONTROL_DEFAULT_EVENT_QUOTA", _catalog_default_quota,
)
# Deployment-only emergency/cutover guard; never disables payment verification.
HOOKSTRIDE_BILLING_RESERVATIONS_PAUSED = env_optional_bool(
    "HOOKSTRIDE_BILLING_RESERVATIONS_PAUSED", False,
)
HOOKSTRIDE_NOTIFICATION_PACK_QUANTITY = env_optional_int("HOOKSTRIDE_NOTIFICATION_PACK_QUANTITY")
HOOKSTRIDE_NOTIFICATION_PACK_AMOUNT_MINOR = env_optional_int(
    "HOOKSTRIDE_NOTIFICATION_PACK_AMOUNT_MINOR",
)
HOOKSTRIDE_PAID_ALERTS_PER_PROJECT_HOUR = env_optional_int(
    "HOOKSTRIDE_PAID_ALERTS_PER_PROJECT_HOUR",
)
HOOKSTRIDE_PAID_ALERTS_PER_WORKSPACE_HOUR = env_optional_int(
    "HOOKSTRIDE_PAID_ALERTS_PER_WORKSPACE_HOUR",
)

HOOKSTRIDE_COMMERCIAL_ENTITLEMENTS_ENABLED = True

# Preserve the legacy Free offer independently of custom workspace quotas.
HOOKSTRIDE_FREE_PLAN = {
    "code": "free",
    "monthly_event_quota": (
        CONTROL_DEFAULT_EVENT_QUOTA if HOOKSTRIDE_BILLING_DEV_SANDBOX_CATALOG else 1000
    ),
    "currency": "GHS",
}
CONTROL_API_KEY_DEFAULT_EXPIRY_DAYS = env_optional_int(
    "CONTROL_API_KEY_DEFAULT_EXPIRY_DAYS", 90
)
CONTROL_AUTH_RATE = env_optional_text("CONTROL_AUTH_RATE", "20/hour")

# Passwordless sign-in and Google OpenID Connect; deploy with trusted HTTPS.
RESEND_API_KEY = os.getenv("RESEND_API_KEY", "")
AUTH_EMAIL_FROM = os.getenv("AUTH_EMAIL_FROM", "")
SUPPORT_EMAIL_FROM = os.getenv("SUPPORT_EMAIL_FROM", "").strip()
HOOKSTRIDE_SUPPORT_EMAIL = os.getenv("HOOKSTRIDE_SUPPORT_EMAIL", "").strip()
SUPPORT_NOTIFICATION_EMAIL = (
    os.getenv("SUPPORT_NOTIFICATION_EMAIL", "").strip() or HOOKSTRIDE_SUPPORT_EMAIL
)
SUPPORT_CONVERSATION_RETENTION_DAYS = env_optional_int(
    "SUPPORT_CONVERSATION_RETENTION_DAYS", 30
)
SUPPORT_AI_API_KEY = os.getenv("SUPPORT_AI_API_KEY", "")
SUPPORT_AI_MODEL = env_optional_text("SUPPORT_AI_MODEL", "gpt-6-luna")
SUPPORT_AI_BASE_URL = env_optional_text("SUPPORT_AI_BASE_URL", "https://api.openai.com/v1")
if SUPPORT_AI_API_KEY and (
    not SUPPORT_AI_BASE_URL.startswith("https://")
    or "@" in SUPPORT_AI_BASE_URL
    or "?" in SUPPORT_AI_BASE_URL
    or "#" in SUPPORT_AI_BASE_URL
):
    raise ImproperlyConfigured("SUPPORT_AI_BASE_URL must be a secure HTTPS origin/path.")
GOOGLE_OAUTH_CLIENT_ID = os.getenv("GOOGLE_OAUTH_CLIENT_ID", "")
GOOGLE_OAUTH_CLIENT_SECRET = os.getenv("GOOGLE_OAUTH_CLIENT_SECRET", "")
PAYSTACK_WEBHOOK_SECRET = os.getenv("PAYSTACK_WEBHOOK_SECRET", "")
# Empty disables automatic renewal; use a separate Fernet key in staging.
PAYSTACK_RENEWAL_ENCRYPTION_KEY = os.getenv("PAYSTACK_RENEWAL_ENCRYPTION_KEY", "")
HOOKSTRIDE_RENEWAL_SANDBOX = os.getenv("HOOKSTRIDE_RENEWAL_SANDBOX", "0") == "1"


if WEBHOOK_MAX_ATTEMPTS < 1:
    raise ImproperlyConfigured("WEBHOOK_MAX_ATTEMPTS must be at least 1.")
if WEBHOOK_REQUEST_TIMEOUT_SECONDS <= 0:
    raise ImproperlyConfigured(
        "WEBHOOK_REQUEST_TIMEOUT_SECONDS must be greater than 0."
    )
if WEBHOOK_DELIVERY_LEASE_SECONDS < 1:
    raise ImproperlyConfigured("WEBHOOK_DELIVERY_LEASE_SECONDS must be at least 1.")
if WEBHOOK_MAX_PAYLOAD_BYTES < 1:
    raise ImproperlyConfigured("WEBHOOK_MAX_PAYLOAD_BYTES must be at least 1.")
if WEBHOOK_MAX_RESPONSE_BODY_BYTES < 0:
    raise ImproperlyConfigured("WEBHOOK_MAX_RESPONSE_BODY_BYTES cannot be negative.")
if min(WEBHOOK_FREE_LOG_RETENTION_DAYS, WEBHOOK_EVENT_RETENTION_DAYS,
       WEBHOOK_TEAM_LOG_RETENTION_DAYS, WEBHOOK_OUTBOUND_RECEIPT_RETENTION_DAYS) < 1:
    raise ImproperlyConfigured("Webhook retention windows must be at least one day.")
if WEBHOOK_RECONCILE_INTERVAL_SECONDS < 10:
    raise ImproperlyConfigured(
        "WEBHOOK_RECONCILE_INTERVAL_SECONDS must be at least 10."
    )
if not 1 <= WEBHOOK_RECOVERY_POLL_SECONDS <= 10:
    raise ImproperlyConfigured("WEBHOOK_RECOVERY_POLL_SECONDS must be between 1 and 10.")
if WEBHOOK_RECONCILE_BATCH_SIZE < 1:
    raise ImproperlyConfigured("WEBHOOK_RECONCILE_BATCH_SIZE must be at least 1.")
if CELERY_WORKER_PREFETCH_MULTIPLIER < 1:
    raise ImproperlyConfigured("CELERY_WORKER_PREFETCH_MULTIPLIER must be at least 1.")
if CONTROL_TOKEN_TTL_HOURS < 1:
    raise ImproperlyConfigured("CONTROL_TOKEN_TTL_HOURS must be at least 1.")
if CONTROL_API_KEY_DEFAULT_EXPIRY_DAYS < 0:
    raise ImproperlyConfigured(
        "CONTROL_API_KEY_DEFAULT_EXPIRY_DAYS cannot be negative."
    )

# Outbound keys use a separate deployment keyring; never derive it from cookies.
WEBHOOK_SIGNING_KEYS = os.getenv("WEBHOOK_SIGNING_KEYS", "")
WEBHOOK_SIGNING_ACTIVE_KEY_ID = os.getenv("WEBHOOK_SIGNING_ACTIVE_KEY_ID", "k1")
WEBHOOK_SIGNING_WRITE_MODE = os.getenv("WEBHOOK_SIGNING_WRITE_MODE", "encrypted")
# Temporary read compatibility while an existing fleet is upgraded/backfilled.
WEBHOOK_SIGNING_ALLOW_PLAINTEXT = env_optional_bool("WEBHOOK_SIGNING_ALLOW_PLAINTEXT", True)

# Advanced routing is available by plan; public ingress retains its security gate.
WEBHOOK_GO_ADVANCED_ROUTE_CONDITIONS_ENABLED = True
WEBHOOK_MAX_FANOUT = env_optional_int("WEBHOOK_MAX_FANOUT", 25)
WEBHOOK_INGRESS_RECEIPT_RETENTION_DAYS = env_optional_int(
    "WEBHOOK_INGRESS_RECEIPT_RETENTION_DAYS", 365
)
WEBHOOK_INGRESS_ENCRYPTION_KEY = os.getenv("WEBHOOK_INGRESS_ENCRYPTION_KEY", "")
WEBHOOK_EGRESS_PROXY = os.getenv("WEBHOOK_EGRESS_PROXY", "").strip()
WEBHOOK_INGRESS_ENABLED = env_optional_bool("WEBHOOK_INGRESS_ENABLED", False)
# Explicit opt-in for existing public HTTP and nonstandard-port destinations.
# The production proxy still blocks non-public IPs and metadata addresses.
WEBHOOK_EGRESS_LEGACY_DESTINATIONS = env_optional_bool(
    "WEBHOOK_EGRESS_LEGACY_DESTINATIONS", False
)
if WEBHOOK_INGRESS_ENABLED and not DEBUG and not WEBHOOK_EGRESS_PROXY:
    raise ImproperlyConfigured(
        "WEBHOOK_EGRESS_PROXY is required for production inbound gateway; "
        "configure an outbound filtering proxy that blocks private/metadata destinations."
    )

if WEBHOOK_INGRESS_ENABLED:
    try:
        _source_key_bytes = base64.urlsafe_b64decode(
            WEBHOOK_INGRESS_ENCRYPTION_KEY.encode("ascii")
        )
    except (ValueError, UnicodeError, binascii.Error) as exc:
        raise ImproperlyConfigured(
            "WEBHOOK_INGRESS_ENCRYPTION_KEY must be URL-safe base64."
        ) from exc
    if len(_source_key_bytes) != 32:
        raise ImproperlyConfigured(
            "WEBHOOK_INGRESS_ENCRYPTION_KEY must decode to exactly 32 bytes."
        )
if (
    WEBHOOK_INGRESS_ENABLED
    and max(
        WEBHOOK_EVENT_RETENTION_DAYS,
        WEBHOOK_FREE_LOG_RETENTION_DAYS,
        WEBHOOK_TEAM_LOG_RETENTION_DAYS,
    ) >= WEBHOOK_INGRESS_RECEIPT_RETENTION_DAYS
):
    raise ImproperlyConfigured(
        "Receipt retention must exceed outbound event/payload retention."
    )
if not 1 <= WEBHOOK_MAX_FANOUT <= 100:
    raise ImproperlyConfigured("WEBHOOK_MAX_FANOUT must be between 1 and 100.")

WEBHOOK_DATABASE_IDLE_MODE = env_optional_bool("WEBHOOK_DATABASE_IDLE_MODE", False)
WEBHOOK_DATABASE_PROBE_INTERVAL_SECONDS = env_optional_int(
    "WEBHOOK_DATABASE_PROBE_INTERVAL_SECONDS", 21600
)
if WEBHOOK_DATABASE_PROBE_INTERVAL_SECONDS not in {1800, 3600, 7200, 21600, 43200, 86400}:
    raise ImproperlyConfigured(
        "WEBHOOK_DATABASE_PROBE_INTERVAL_SECONDS must be 1800, 3600, 7200, "
        "21600, 43200 or 86400."
    )
# Align frequent database maintenance to the same windows so idle serverless
# compute can suspend between them. Immediate event publication/retries stay on.
_database_maintenance_schedule = crontab(minute="*/30")

CELERY_BEAT_SCHEDULE = {
    "deliver-credit-hold-expiry-notices": {
        "task": "apps.billing.tasks.deliver_credit_hold_expiry_notices", "schedule": 60.0,
    },
    "reconcile-webhook-delivery-queue": {
        "task": "apps.webhooks.tasks.reconcile_delivery_queue",
        "schedule": (
            _database_maintenance_schedule
            if WEBHOOK_DATABASE_IDLE_MODE
            else WEBHOOK_RECONCILE_INTERVAL_SECONDS
        ),
    },
    "verify-delivery-worker-heartbeat": {
        "task": "apps.webhooks.tasks.record_worker_heartbeat",
        "schedule": 60.0,
    },
    "reconcile-unresolved-payments": {
        "task": "apps.billing.tasks.reconcile_unresolved_payments",
        "schedule": 60.0,
    },
    "renew-team-periods": {
        "task": "apps.billing.tasks.renew_team_periods",
        "schedule": 300.0,
    },
    "expire-direct-prepaid-subscriptions": {
        "task": "apps.controlplane.tasks.expire_direct_billing_periods",
        "schedule": 24 * 60 * 60,
    },
    "prune-login-metadata": {
        "task": "apps.security.tasks.prune_login_metadata",
        "schedule": 900.0,
    },
    "prune-account-email-changes": {
        "task": "apps.security.tasks.prune_account_email_changes",
        "schedule": 900.0,
    },
    "prune-saml-proof-state": {
        "task": "apps.security.tasks.prune_saml_proof_state",
        "schedule": 900.0,
    },
    "prune-backup-passkey-proofs": {
        "task": "apps.security.tasks.prune_backup_passkey_proofs",
        "schedule": 60.0,
    },
    "prune-support-conversations": {
        "task": "apps.support.tasks.prune_support_conversations",
        "schedule": 86400.0,
    },
    "deliver-support-notifications": {
        "task": "apps.support.tasks.deliver_support_outbox",
        "schedule": _database_maintenance_schedule if WEBHOOK_DATABASE_IDLE_MODE else 300.0,
    },
    "deliver-opted-in-failure-alerts": {
        "task": "apps.alerts.tasks.deliver_failure_alerts",
        "schedule": _database_maintenance_schedule if WEBHOOK_DATABASE_IDLE_MODE else 60.0,
    },
    "reconcile-opted-in-failure-alerts": {
        "task": "apps.alerts.tasks.reconcile_failure_alerts",
        "schedule": _database_maintenance_schedule if WEBHOOK_DATABASE_IDLE_MODE else 300.0,
    },
    "prune-expired-terminal-events": {
        "task": "apps.webhooks.tasks.prune_expired_terminal_events",
        "schedule": 24 * 60 * 60,
    },
}

# Hookstride is served behind Coolify's trusted HTTPS reverse proxy in production.
# Non-secret security defaults belong here; Compose selects DEBUG mode only.
# For a non-proxied production deployment explicitly disable proxy-header trust.
if env_bool("DJANGO_TRUST_PROXY_SSL_HEADER", default=not DEBUG):
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
SECURE_SSL_REDIRECT = env_bool("DJANGO_SECURE_SSL_REDIRECT", default=not DEBUG)
SESSION_COOKIE_SECURE = env_bool("DJANGO_SESSION_COOKIE_SECURE", default=not DEBUG)
CSRF_COOKIE_SECURE = env_bool("DJANGO_CSRF_COOKIE_SECURE", default=not DEBUG)
SECURE_HSTS_SECONDS = env_optional_int(
    "DJANGO_SECURE_HSTS_SECONDS", 3600 if not DEBUG else 0
)
SECURE_HSTS_INCLUDE_SUBDOMAINS = env_bool("DJANGO_SECURE_HSTS_INCLUDE_SUBDOMAINS")
SECURE_HSTS_PRELOAD = env_bool("DJANGO_SECURE_HSTS_PRELOAD")

LOG_LEVEL = env_optional_text("LOG_LEVEL", "INFO")
LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "handlers": {
        "console": {"class": "logging.StreamHandler"},
        "null": {"class": "logging.NullHandler"},
    },
    "root": {"handlers": ["console"], "level": LOG_LEVEL},
    # Webhook URLs may carry credentials in path segments.
    "loggers": {
        "httpx": {"level": "WARNING"},
        "httpcore": {"level": "WARNING"},
        # PySAML2 diagnostics may contain full untrusted assertions and NameIDs.
        "saml2": {"handlers": ["null"], "propagate": False},
        "xmlschema": {"handlers": ["null"], "propagate": False},
    },
}

# Exact externally configured origin used for Paystack's Next.js callback.
GO_DELIVERY_PROJECT_ID = env_optional_text("HOOKSTRIDE_GO_DELIVERY_PROJECT_ID", "")
GO_DASHBOARD_PROJECT_ID = env_optional_text("HOOKSTRIDE_GO_DASHBOARD_PROJECT_ID", "")
GO_PAYLOAD_CONTRACTS_ENABLED = True
GO_DASHBOARD_ORIGIN = env_optional_text("HOOKSTRIDE_GO_DASHBOARD_ORIGIN", "")
GO_DESTINATION_PROBE_ORIGIN = env_optional_text("HOOKSTRIDE_GO_DESTINATION_PROBE_ORIGIN", "")
GO_DESTINATION_PROBE_SERVICE_TOKEN = env_optional_text(
    "HOOKSTRIDE_GO_DESTINATION_PROBE_SERVICE_TOKEN", "",
)
GO_EVENT_API_ORIGIN = env_optional_text("HOOKSTRIDE_GO_EVENT_API_ORIGIN", "")
GO_INBOUND_ORIGIN = env_optional_text("HOOKSTRIDE_GO_INBOUND_ORIGIN", "")
# Global readiness fences must not be tied to a single workspace or project.
GO_TRUSTED_REFERENCE_ROLLOUT = env_optional_bool("HOOKSTRIDE_GO_TRUSTED_REFERENCE_ROLLOUT")
GO_TRUSTED_REFERENCE_DATABASE_URL = env_optional_text(
    "HOOKSTRIDE_GO_TRUSTED_REFERENCE_DATABASE_URL", "",
)
GO_TRUSTED_REFERENCE_TARGET_ID = env_optional_text(
    "HOOKSTRIDE_GO_TRUSTED_REFERENCE_TARGET_ID", "",
)
GO_SCOPED_EVENT_KEYS_ENABLED = env_bool("HOOKSTRIDE_GO_SCOPED_EVENT_KEYS_ENABLED", False)
GO_NATIVE_SOURCE_PREVIEW_PROVIDER = env_optional_text(
    "HOOKSTRIDE_GO_NATIVE_SOURCE_PREVIEW_PROVIDER", "",
)
GO_DASHBOARD_READ_TOKEN = env_optional_text("HOOKSTRIDE_GO_DASHBOARD_READ_TOKEN", "")
GO_DASHBOARD_REPLAY_TOKEN = env_optional_text("HOOKSTRIDE_GO_DASHBOARD_REPLAY_TOKEN", "")
# Dedicated execute-only polling control credential; dormant until commissioned.
GO_POLLING_CONTROL_DATABASE_URL = env_optional_text(
    "HOOKSTRIDE_GO_POLLING_CONTROL_DATABASE_URL", "",
)
GO_POLLING_TARGET_ID = env_optional_text("HOOKSTRIDE_GO_FLEET_TARGET_ID", "")
# Alert availability is further gated by project ownership, plan and preference.
GO_RECOVERY_ALERTS_ENABLED = env_optional_bool("HOOKSTRIDE_GO_RECOVERY_ALERTS_ENABLED", True)
GO_TERMINAL_ALERTS_ENABLED = env_optional_bool("HOOKSTRIDE_GO_TERMINAL_ALERTS_ENABLED", True)
if GO_RECOVERY_ALERTS_ENABLED or GO_TERMINAL_ALERTS_ENABLED:
    CELERY_IMPORTS = (*globals().get("CELERY_IMPORTS", ()), "apps.alerts.recovery_tasks")
if GO_RECOVERY_ALERTS_ENABLED:
    CELERY_BEAT_SCHEDULE["reconcile-go-recovery-alerts"] = {
        "task": "apps.alerts.recovery_tasks.reconcile_recovery_alerts", "schedule": 60.0,
    }
    CELERY_BEAT_SCHEDULE["deliver-go-recovery-alerts"] = {
        "task": "apps.alerts.recovery_tasks.deliver_recovery_alerts", "schedule": 60.0,
    }
if GO_TERMINAL_ALERTS_ENABLED:
    CELERY_BEAT_SCHEDULE["reconcile-go-terminal-failures"] = {
        "task": "apps.alerts.recovery_tasks.reconcile_go_terminal_failures", "schedule": 60.0,
    }
DASHBOARD_OPTIONAL_MFA = env_bool("HOOKSTRIDE_DASHBOARD_OPTIONAL_MFA", default=False)

# Unreleased opt-in local preview; independent of destination delivery.
WEBHOOK_LOCAL_FORWARDING_ENABLED = env_bool("WEBHOOK_LOCAL_FORWARDING_ENABLED", False)

# Schedule bounded preview cleanup only in deployments with both features enabled.
if WEBHOOK_INGRESS_ENABLED and WEBHOOK_LOCAL_FORWARDING_ENABLED:
    CELERY_BEAT_SCHEDULE["prune-local-forwarding-sessions"] = {
        "task": "apps.ingress.tasks.prune_local_forwarding_sessions",
        "schedule": 60.0,
    }

# Account erasure is enabled only after the separate erasure journal and
# pre-access backup restore procedure have been commissioned.
ACCOUNT_ERASURE_JOURNAL_DSN = env_optional_text("HOOKSTRIDE_ACCOUNT_ERASURE_JOURNAL_DSN", "")
ACCOUNT_ERASURE_JOURNAL_KEY = env_optional_text("HOOKSTRIDE_ACCOUNT_ERASURE_JOURNAL_KEY", "")
ACCOUNT_ERASURE_JOURNAL_ID = env_optional_text("HOOKSTRIDE_ACCOUNT_ERASURE_JOURNAL_ID", "")
ACCOUNT_ERASURE_GO_DATABASE_URL = env_optional_text(
    "HOOKSTRIDE_ACCOUNT_ERASURE_GO_DATABASE_URL", "",
)
ACCOUNT_ERASURE_FINANCIAL_RETENTION_DAYS = env_optional_int(
    "HOOKSTRIDE_ACCOUNT_ERASURE_FINANCIAL_RETENTION_DAYS", 0,
)
ACCOUNT_ERASURE_ENABLED = env_bool(
    "HOOKSTRIDE_ACCOUNT_ERASURE_ENABLED",
    bool(ACCOUNT_ERASURE_JOURNAL_DSN and ACCOUNT_ERASURE_JOURNAL_KEY
         and ACCOUNT_ERASURE_JOURNAL_ID and ACCOUNT_ERASURE_GO_DATABASE_URL
         and ACCOUNT_ERASURE_FINANCIAL_RETENTION_DAYS > 0),
)
if ACCOUNT_ERASURE_ENABLED and (
    not HOOKSTRIDE_FRONTEND_ORIGIN.startswith("https://")
    or not ACCOUNT_ERASURE_JOURNAL_DSN
    or len(ACCOUNT_ERASURE_JOURNAL_KEY) < 32
    or ACCOUNT_ERASURE_JOURNAL_DSN in {database_url, ACCOUNT_ERASURE_GO_DATABASE_URL}
    or not ACCOUNT_ERASURE_GO_DATABASE_URL
    or ACCOUNT_ERASURE_FINANCIAL_RETENTION_DAYS <= 0
):
    raise ImproperlyConfigured(
        "Account erasure requires HTTPS, separate databases and financial retention."
    )

if ACCOUNT_ERASURE_ENABLED:
    try:
        UUID(ACCOUNT_ERASURE_JOURNAL_ID)
    except ValueError:
        raise ImproperlyConfigured("Account erasure requires a pinned journal UUID.") from None
    CELERY_IMPORTS = (
        *globals().get("CELERY_IMPORTS", ()), "apps.controlplane.account_erasure_tasks",
    )
    CELERY_BEAT_SCHEDULE["process-account-erasure"] = {
        "task": "apps.controlplane.account_erasure_tasks.process_confirmed_account_erasure",
        "schedule": 60.0,
    }

# Prune Testing metadata on the verified dev deployment only.
if TESTING_WORKSPACE_STAGING:
    CELERY_BEAT_SCHEDULE["prune-testing-simulations"] = {
        "task": "apps.ingress.tasks.prune_testing_simulations",
        "schedule": crontab(minute="*/5"),
    }
