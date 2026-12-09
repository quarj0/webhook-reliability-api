#!/usr/bin/env bash
# Private diagnostics only; never use this bucket for release trust decisions.
set -euo pipefail
umask 077
category="${1:?expected category/name}"
shift
[[ "$category" =~ ^(diagnostics|security|smoke)/[a-z0-9-]+$ ]] || exit 1
paths=()
for path in "$@"; do
  if [[ -e "$path" && ! -L "$path" ]]; then paths+=("$path"); fi
done
if (( ${#paths[@]} == 0 )); then
  echo "::notice::No diagnostic files to archive"
  exit 0
fi
: "${CI_R2_ENDPOINT:?CI_R2_ENDPOINT missing}"
: "${CI_R2_BUCKET:?CI_R2_BUCKET missing}"
: "${AWS_ACCESS_KEY_ID:?AWS_ACCESS_KEY_ID missing}"
: "${AWS_SECRET_ACCESS_KEY:?AWS_SECRET_ACCESS_KEY missing}"
: "${GITHUB_REPOSITORY:?GITHUB_REPOSITORY missing}"
: "${GITHUB_RUN_ID:?GITHUB_RUN_ID missing}"
: "${GITHUB_RUN_ATTEMPT:?GITHUB_RUN_ATTEMPT missing}"
[[ "$CI_R2_ENDPOINT" =~ ^https://[a-f0-9]{32}\.r2\.cloudflarestorage\.com$ ]] || { echo "::error::Expected standard Cloudflare R2 S3 endpoint"; exit 1; }
[[ "$CI_R2_BUCKET" =~ ^[a-z0-9][a-z0-9-]{1,61}[a-z0-9]$ ]] || exit 1
# System installs can be absent from the runner service's inherited PATH.
export PATH="/usr/local/bin:$PATH"
command -v aws >/dev/null || { echo "::error::Install AWS CLI v2 on runner $(hostname) or check its service PATH"; exit 1; }
export AWS_DEFAULT_REGION=auto AWS_EC2_METADATA_DISABLED=true
export AWS_REQUEST_CHECKSUM_CALCULATION=when_required AWS_RESPONSE_CHECKSUM_VALIDATION=when_required
unset AWS_SESSION_TOKEN AWS_PROFILE AWS_DEFAULT_PROFILE
tmp="$(mktemp -d)"
trap 'rm -rf -- "$tmp"' EXIT
archive="$tmp/artifact.tar.gz"
tar -czf "$archive" -- "${paths[@]}"
if (( $(stat -c %s "$archive") > 104857600 )); then
  echo "::error::Diagnostic archive exceeds 100 MiB limit"
  exit 1
fi
key="$category/$GITHUB_REPOSITORY/$GITHUB_RUN_ID/$GITHUB_RUN_ATTEMPT/artifact.tar.gz"
aws --endpoint-url "$CI_R2_ENDPOINT" s3 cp "$archive" "s3://$CI_R2_BUCKET/$key" --only-show-errors --no-progress
printf 'Private R2 artifact: s3://%s/%s\n' "$CI_R2_BUCKET" "$key"
