#!/usr/bin/env bash
# Host-only, opt-in provisioning. No service start, cutover, or database copy.
set +x
set -euo pipefail
umask 077
[[ "$(id -u)" == 0 ]] || { echo "Run with sudo on the production host." >&2; exit 1; }
[[ "${1:-}" == "--prepare-empty-primary" ]] || { echo "Usage: $0 --prepare-empty-primary" >&2; exit 2; }
root=/etc/hookstride/postgres
secret=/root/.config/hookstride/local-primary.env
dsn=/root/.config/hookstride/local-primary-dsn.env
network=hookstride-production-db
volume=hookstride-production-postgres-data
# Never reuse or modify an existing installation, even if partially provisioned.
[[ ! -e "$root" && ! -e "$secret" && ! -e "$dsn" ]] || { echo "Existing primary files; inspect privately. No overwrite." >&2; exit 1; }
if docker network inspect "$network" >/dev/null 2>&1 || docker volume inspect "$volume" >/dev/null 2>&1; then
    echo "Existing database network or volume; refusing to overwrite." >&2
    exit 1
fi
command -v openssl >/dev/null
docker image inspect postgres:17-bookworm >/dev/null 2>&1 || docker pull postgres:17-bookworm
uid=$(docker run --rm --network none --entrypoint id postgres:17-bookworm -u postgres)
gid=$(docker run --rm --network none --entrypoint id postgres:17-bookworm -g postgres)
[[ "$uid" =~ ^[0-9]+$ && "$gid" =~ ^[0-9]+$ ]]
install -d -m 0755 "$root" "$root/tls"
install -d -m 0700 "$root/ca" /root/.config/hookstride
openssl req -x509 -newkey rsa:3072 -nodes -sha256 -days 3650 \
    -subj '/CN=Hookstride Private Database CA' \
    -addext 'basicConstraints=critical,CA:TRUE' \
    -addext 'keyUsage=critical,keyCertSign,cRLSign' \
    -keyout "$root/ca/ca.key" -out "$root/ca/ca.crt" 2>/dev/null
openssl req -new -newkey rsa:3072 -nodes -sha256 \
    -subj '/CN=hookstride-production-postgres' \
    -keyout "$root/tls/server.key" -out "$root/ca/server.csr" 2>/dev/null
printf '%s\n' 'subjectAltName=DNS:hookstride-production-postgres' \
    'basicConstraints=critical,CA:FALSE' 'extendedKeyUsage=serverAuth' > "$root/ca/server.ext"
openssl x509 -req -in "$root/ca/server.csr" -CA "$root/ca/ca.crt" \
    -CAkey "$root/ca/ca.key" -CAcreateserial -days 365 -sha256 \
    -extfile "$root/ca/server.ext" -out "$root/tls/server.crt" 2>/dev/null
openssl verify -CAfile "$root/ca/ca.crt" -verify_hostname hookstride-production-postgres "$root/tls/server.crt"
install -m 0644 "$root/ca/ca.crt" "$root/ca.crt"
chown "$uid:$gid" "$root/tls/server.key"
chmod 0600 "$root/tls/server.key"
chmod 0644 "$root/tls/server.crt"
admin=$(openssl rand -hex 32)
app=$(openssl rand -hex 32)
printf 'POSTGRES_ADMIN_PASSWORD=%s\nHOOKSTRIDE_DB_PASSWORD=%s\n' "$admin" "$app" > "$secret"
printf 'HOOKSTRIDE_TARGET_DATABASE_URL=postgresql://hookstride:%s@hookstride-production-postgres:5432/hookstride?sslmode=verify-full&sslrootcert=/run/hookstride-db/ca.crt\n' "$app" > "$dsn"
unset admin app
docker network create --internal --label hookstride.role=production-database "$network" >/dev/null
docker volume create --label hookstride.role=production-database "$volume" >/dev/null
echo "Prepared private network, persistent volume, TLS certificates and root-only credentials."
echo "No database started. Check source PostgreSQL major and image version before starting."
