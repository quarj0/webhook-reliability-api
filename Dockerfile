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

# Compile hashed WhiteNoise assets offline: no live DATABASE_URL, Redis or
# deploy-time settings are needed. Django's build-only settings do not load
# production secrets, and collectstatic never connects to Neon.
RUN python manage.py collectstatic \
    --settings=config.static_build_settings \
    --noinput --traceback --verbosity 2

# Next.js owns all production HTML. Keep historical Django templates in source
# only for DEBUG-mode regression tests; do not package them into the API image.
RUN find apps config -type d -name templates -prune -exec rm -rf {} +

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
