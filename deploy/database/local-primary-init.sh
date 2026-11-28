#!/bin/sh
set -eu
# Official entrypoint runs this only on a new volume, as the postgres OS user.
# psql variable quoting prevents password interpolation into SQL syntax.
psql --no-psqlrc -v ON_ERROR_STOP=1 --username postgres --dbname postgres <<'SQL'
\getenv app_password HOOKSTRIDE_DB_PASSWORD
CREATE ROLE hookstride LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION PASSWORD :'app_password';
CREATE DATABASE hookstride OWNER hookstride TEMPLATE template0;
REVOKE CONNECT ON DATABASE hookstride FROM PUBLIC;
GRANT CONNECT ON DATABASE hookstride TO hookstride;
SQL
