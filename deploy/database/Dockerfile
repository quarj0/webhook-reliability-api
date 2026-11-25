# Operator-only tools. Never replace the API/worker image with this image.
ARG APP_IMAGE=hookstride-production-isolation:ci
FROM ${APP_IMAGE}
USER root
RUN apt-get update \
    && apt-get install -y --no-install-recommends postgresql-client-17 age rclone \
    && rm -rf /var/lib/apt/lists/*
COPY --chown=appuser:appuser scripts/ops /app/scripts/ops
USER appuser
CMD ["python", "scripts/ops/database_archive.py", "--help"]
