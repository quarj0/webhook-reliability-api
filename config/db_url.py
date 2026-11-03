"""Strict PostgreSQL DATABASE_URL decoding without an extra dependency."""

from urllib.parse import parse_qsl, unquote, urlsplit

from django.core.exceptions import ImproperlyConfigured


def parse_postgres_url(
    value: str, *, conn_max_age: int = 60, require_ssl: bool = False
) -> dict:
    """Convert a PostgreSQL connection URL into Django DATABASES settings.

    Never include the supplied URL or parsed credentials in errors.
    """
    try:
        parsed = urlsplit(value)
        if parsed.scheme not in {"postgres", "postgresql"}:
            raise ValueError("unsupported scheme")
        if parsed.fragment or not parsed.hostname:
            raise ValueError("missing hostname or unexpected fragment")
        if not parsed.username or parsed.password is None or not parsed.password:
            raise ValueError("missing username or password")
        name = unquote(parsed.path.removeprefix("/"))
        if not name or "/" in name:
            raise ValueError("missing or invalid database name")
        port = parsed.port or 5432
        if not 1 <= port <= 65535:
            raise ValueError("port out of range")
        options = {}
        for key, val in parse_qsl(
            parsed.query, keep_blank_values=True, strict_parsing=True
        ):
            if not key or key in options:
                raise ValueError("invalid or repeated URL parameter")
            options[key] = val
        if require_ssl:
            options.setdefault("sslmode", "require")
            if options["sslmode"] not in {"require", "verify-ca", "verify-full"}:
                raise ValueError("production database must require SSL")
    except ValueError, UnicodeError:
        raise ImproperlyConfigured(
            "DATABASE_URL must be a valid PostgreSQL URL with credentials, "
            "hostname and database name; production requires TLS."
        ) from None

    return {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": name,
        "USER": unquote(parsed.username),
        "PASSWORD": unquote(parsed.password),
        "HOST": parsed.hostname,
        "PORT": port,
        "CONN_MAX_AGE": conn_max_age,
        "OPTIONS": options,
    }
