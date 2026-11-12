#!/usr/bin/env bash
# Run privately on the operator host, never in CI or through a chat transcript.
set +x
set -euo pipefail
umask 077
[[ "$(id -u)" == 0 ]] || { echo 'Run in the private server/host root terminal.' >&2; exit 1; }
mode=${1:-}
case "$mode" in migration|backup) ;; *) echo 'Usage: bash configure_private_env.sh migration|backup' >&2; exit 2;; esac
directory=/root/.config/hookstride
install -d -m 700 "$directory"
destination="$directory/database-$mode.env"
[[ ! -e "$destination" ]] || { echo 'Private file already exists; edit it privately instead of replacing it.' >&2; exit 1; }
prompt() {
    local name=$1 label=$2
    read -r -s -p "$label: " "$name"
    printf '\n' >&2
    [[ -n "${!name}" ]] || { echo 'A required private value was empty.' >&2; exit 1; }
}
prompt source_url 'Source direct/session PostgreSQL URL (hidden)'
prompt age_recipient 'Public age recipient'
if [[ "$mode" == migration ]]; then
    prompt target_url 'Empty Neon direct PostgreSQL URL (hidden)'
    prompt signing_keys 'Complete signing-keyring JSON from recovery copy (hidden)'
    prompt active_key 'Active signing key ID (usually k1)'
    printf '%s' "$signing_keys" | HOOKSTRIDE_ACTIVE_ID="$active_key" python3 -c '
import base64,json,os,re,sys
try:
    keys=json.load(sys.stdin)
    assert isinstance(keys,dict) and keys and os.environ["HOOKSTRIDE_ACTIVE_ID"] in keys
    assert all(isinstance(k,str) and re.fullmatch(r"[a-zA-Z0-9_-]{1,32}",k)
               and isinstance(v,str) and len(base64.b64decode(v,altchars=b"-_",validate=True))==32
               for k,v in keys.items())
except Exception:
    print("Invalid keyring JSON, active ID or 32-byte key; no file saved.",file=sys.stderr)
    sys.exit(1)
'
else
    prompt storage_endpoint 'Supabase HTTPS S3 endpoint (hidden)'
    prompt storage_region 'Supabase S3 region'
    prompt storage_bucket 'Private backup bucket name'
    prompt storage_access 'Server-only S3 access-key ID (hidden)'
    prompt storage_secret 'Server-only S3 secret access key (hidden)'
fi
temporary=$(mktemp "$directory/.pending-env.XXXXXXXX")
trap 'rm -f -- "$temporary"' EXIT
{
    printf '%s\n' "HOOKSTRIDE_SOURCE_DATABASE_URL=$source_url"
    printf '%s\n' "HOOKSTRIDE_BACKUP_AGE_RECIPIENT=$age_recipient"
    if [[ "$mode" == migration ]]; then
        printf '%s\n' "HOOKSTRIDE_TARGET_DATABASE_URL=$target_url"
        printf '%s\n' "WEBHOOK_SIGNING_KEYS=$signing_keys" "WEBHOOK_SIGNING_ACTIVE_KEY_ID=$active_key"
        printf '%s\n' 'HOOKSTRIDE_BACKUP_AGE_IDENTITY_FILE=/run/keys/backup.agekey'
    else
        printf '%s\n' "HOOKSTRIDE_BACKUP_S3_ENDPOINT=$storage_endpoint"
        printf '%s\n' "HOOKSTRIDE_BACKUP_S3_REGION=$storage_region" "HOOKSTRIDE_BACKUP_S3_BUCKET=$storage_bucket"
        printf '%s\n' "HOOKSTRIDE_BACKUP_S3_ACCESS_KEY_ID=$storage_access"
        printf '%s\n' "HOOKSTRIDE_BACKUP_S3_SECRET_ACCESS_KEY=$storage_secret"
    fi
} > "$temporary"
# An atomic link refuses to clobber a concurrently created private file.
ln "$temporary" "$destination"
printf 'Saved private %s configuration at %s (no values printed).\n' "$mode" "$destination"
