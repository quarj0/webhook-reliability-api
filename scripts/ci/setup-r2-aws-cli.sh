#!/usr/bin/env bash
# No cloud credentials are needed or passed to this step.
set -euo pipefail
umask 077
: "${RUNNER_TEMP:?}" "${GITHUB_PATH:?}"
export PATH="$PATH:/usr/local/bin"
if [[ "${CI_R2_FORCE_AWS_BOOTSTRAP:-false}" != true ]] && command -v aws >/dev/null && [[ "$(aws --version 2>&1)" == aws-cli/2.* ]]; then
  dirname "$(command -v aws)" >> "$GITHUB_PATH"
  aws --version
  exit 0
fi
for cmd in curl gpg unzip; do command -v "$cmd" >/dev/null || { echo "::error::Missing bootstrap prerequisite: $cmd"; exit 1; }; done
[[ "$(uname -s)/$(uname -m)" == Linux/x86_64 ]] || { echo "::error::Unsupported runner platform"; exit 1; }
key="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/aws-cli-signing-key.asc"
version=2.43.6
fingerprint=FB5DB77FD5C118B80511ADA8A6310ACC4672475C
root="$(mktemp -d "$RUNNER_TEMP/hookstride-aws-cli.XXXXXX")"
cleanup() { rm -rf -- "$root/download"; }
trap cleanup EXIT
mkdir -p "$root/download/gnupg" "$root/bin"
chmod 700 "$root/download/gnupg"
export GNUPGHOME="$root/download/gnupg"
gpg --batch --import "$key"
actual="$(gpg --batch --with-colons --fingerprint --list-keys | awk -F: '$1=="fpr" {print $10; exit}')"
[[ "$actual" == "$fingerprint" ]] || { echo "::error::AWS CLI signing key fingerprint mismatch"; exit 1; }
url="https://awscli.amazonaws.com/awscli-exe-linux-x86_64-$version.zip"
curl --proto "=https" --tlsv1.2 -fsSL --retry 2 --connect-timeout 15 --max-time 150 "$url" -o "$root/download/aws.zip"
curl --proto "=https" --tlsv1.2 -fsSL --retry 2 --connect-timeout 15 --max-time 30 "$url.sig" -o "$root/download/aws.zip.sig"
gpg --batch --status-fd 1 --verify "$root/download/aws.zip.sig" "$root/download/aws.zip" > "$root/download/verification"
awk -v f="$fingerprint" '$2=="VALIDSIG" && ($3==f || $NF==f) {ok=1} END {exit !ok}' "$root/download/verification"
unzip -q "$root/download/aws.zip" -d "$root/download"
"$root/download/aws/install" --install-dir "$root/install" --bin-dir "$root/bin"
[[ "$("$root/bin/aws" --version 2>&1)" == "aws-cli/$version "* ]]
printf '%s\n' "$root/bin" >> "$GITHUB_PATH"
"$root/bin/aws" --version
