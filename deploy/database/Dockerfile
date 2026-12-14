# Operator-only tools. Never replace the API/worker image with this image.
ARG APP_IMAGE=hookstride-production-isolation:ci
FROM ${APP_IMAGE}
USER root
# PGDG supplies the matching PostgreSQL 18 client on the Debian application base.
RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates curl gpg \
    && install -d /usr/share/postgresql-common/pgdg \
    && curl --fail --silent --show-error --location \
       https://www.postgresql.org/media/keys/ACCC4CF8.asc \
       -o /usr/share/postgresql-common/pgdg/apt.postgresql.org.asc \
    && gpg --batch --show-keys --with-colons /usr/share/postgresql-common/pgdg/apt.postgresql.org.asc \
       | grep -q '^fpr:::::::::B97B0AFCAA1A47F044F244A07FCC7D46ACCC4CF8:' \
    && . /etc/os-release \
    && printf 'deb [signed-by=/usr/share/postgresql-common/pgdg/apt.postgresql.org.asc] https://apt.postgresql.org/pub/repos/apt %s-pgdg main\n' "$VERSION_CODENAME" \
       > /etc/apt/sources.list.d/pgdg.list \
    && apt-get update \
    && apt-get install -y --no-install-recommends postgresql-client-18 age rclone \
    && test "$(pg_dump --version | cut -d" " -f3 | cut -d. -f1)" = 18 \
    && test "$(pg_restore --version | cut -d" " -f3 | cut -d. -f1)" = 18 \
    && rm -rf /var/lib/apt/lists/*
COPY --chown=appuser:appuser scripts/ops /app/scripts/ops
USER appuser
CMD ["python", "scripts/ops/database_archive.py", "--help"]
