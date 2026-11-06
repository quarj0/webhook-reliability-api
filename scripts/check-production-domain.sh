#!/usr/bin/env bash
# Read-only public-domain checks. No credentials or destructive API calls.
set -euo pipefail

SITE="https://hookstride.com"
API="https://api.hookstride.com"
tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT

check() {
  local url="$1" output="$2" code
  code="$(curl --silent --show-error --retry 2 --retry-delay 2 --connect-timeout 10 \
    --max-time 25 --output "$output" --write-out '%{http_code}' "$url")" || {
      echo "FAIL: unable to reach $url" >&2
      return 1
    }
  if [[ "$code" != 200 ]]; then
    echo "FAIL: $url returned HTTP $code (expected 200)" >&2
    return 1
  fi
  echo "PASS: $url (HTTP 200)"
}

check "$SITE/" "$tmp/home"
check "$SITE/docs" "$tmp/docs"
check "$SITE/robots.txt" "$tmp/robots"
check "$SITE/sitemap.xml" "$tmp/sitemap"
check "$API/health/" "$tmp/health"
check "$API/ready/" "$tmp/ready"

if ! grep -Fq "Sitemap: $SITE/sitemap.xml" "$tmp/robots"; then
  echo "FAIL: robots.txt does not advertise the new production sitemap" >&2
  exit 1
fi
if ! grep -Fq "<loc>$SITE/</loc>" "$tmp/sitemap"; then
  echo "FAIL: sitemap.xml does not include the new production homepage" >&2
  exit 1
fi
if grep -Fq 'hookstride.voteeasy.net' "$tmp/sitemap"; then
  echo "FAIL: production sitemap still includes the old frontend hostname" >&2
  exit 1
fi
echo "PASS: production robots and sitemap contain the correct domain"
