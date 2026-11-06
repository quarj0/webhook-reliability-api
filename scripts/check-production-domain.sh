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

# Before the main-branch deployment, live SEO files may still reflect the
# previous Worker release. Require exact contents only after deployment.
seo_fail=0
if ! grep -Fq "Sitemap: $SITE/sitemap.xml" "$tmp/robots"; then
  echo "WARN: deployed robots.txt does not yet advertise the new sitemap" >&2
  seo_fail=1
fi
if ! grep -Fq "<loc>$SITE/</loc>" "$tmp/sitemap"; then
  echo "WARN: deployed sitemap.xml does not yet include the new homepage" >&2
  seo_fail=1
fi
if grep -Fq 'hookstride.voteeasy.net' "$tmp/sitemap"; then
  echo "WARN: deployed sitemap.xml still includes an old hostname" >&2
  seo_fail=1
fi
if [[ "$seo_fail" -eq 1 && "${HOOKSTRIDE_STRICT_SEO:-0}" == "1" ]]; then
  echo "FAIL: production SEO files must be corrected after deployment" >&2
  exit 1
fi
if [[ "$seo_fail" -eq 0 ]]; then
  echo "PASS: production robots and sitemap contain the correct domain"
fi
