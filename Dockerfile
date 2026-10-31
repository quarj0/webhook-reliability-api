# Compile native dependencies only in the builder; keep compilers out of production.
FROM python:3.14.6-slim AS builder

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_LINK_MODE=copy \
    PATH="/app/.venv/bin:$PATH"

COPY --from=ghcr.io/astral-sh/uv:0.12.4 /uv /uvx /bin/

# Fallback when a pinned dependency has no compatible wheel.
# CFFI requires a C compiler and libffi headers for source installations.
RUN apt-get update \
    && apt-get install -y --no-install-recommends build-essential libffi-dev libssl-dev pkg-config rustc cargo \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY pyproject.toml uv.lock README.md ./
RUN uv sync --frozen --no-dev --no-install-project

COPY . .
RUN uv sync --frozen --no-dev

# collectstatic is an image-build operation, not a deployment migration.
# Use fixed, nonsecret production-shaped settings so Coolify build ARGs
# (including DATABASE_URL) cannot make builds depend on Neon availability.
# No PostgreSQL connection is opened by collectstatic.
RUN DJANGO_DEBUG=0 \
    DJANGO_SECRET_KEY="temporary-build-only-key-not-for-runtime-00000000000000000000000000" \
    DJANGO_ALLOWED_HOSTS=localhost \
    DATABASE_URL="postgresql://build:build@localhost/build?sslmode=require" \
    WEBHOOK_INGRESS_ENABLED=0 \
    RAPIDAPI_ENABLED=0 \
    python manage.py collectstatic --noinput

# Runtime contains only application artifacts and libffi runtime, not gcc or headers.
FROM python:3.14.6-slim AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH="/app/.venv/bin:$PATH"

RUN apt-get update \
    && apt-get install -y --no-install-recommends libffi8 \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --create-home --uid 10001 appuser

WORKDIR /app
COPY --from=builder --chown=appuser:appuser /app /app

USER appuser

EXPOSE 8000

CMD ["gunicorn", "config.wsgi:application", "--bind", "0.0.0.0:8000", "--workers", "3", "--timeout", "30", "--access-logfile", "-", "--error-logfile", "-"]
