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
    --max-time 25 --dump-header "$output.headers" --output "$output" --write-out '%{http_code}' "$url")" || {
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

# Check what Google actually sees, rather than treating HTTP 200 as indexable.
# Pre-deployment checks warn for old Worker output; strict checks run after rollout.
verify_indexing() {
  local file="$1" expected="$2"
  python3 - "$file" "$expected" <<'PY'
import sys
from html.parser import HTMLParser

class PageMetadata(HTMLParser):
    def __init__(self):
        super().__init__()
        self.canonical = []
        self.robots = []

    def handle_starttag(self, tag, attrs):
        data = dict(attrs)
        if tag == "link" and "canonical" in data.get("rel", "").lower().split():
            self.canonical.append(data.get("href", ""))
        if tag == "meta" and data.get("name", "").lower() in {"robots", "googlebot"}:
            self.robots.append(data.get("content", ""))

filename, expected = sys.argv[1:]
page = PageMetadata()
with open(filename, encoding="utf-8") as source:
    page.feed(source.read())

errors = []
if page.canonical != [expected]:
    errors.append(f"canonical expected {expected}; found {page.canonical!r}")
if any("noindex" in rule.lower() for rule in page.robots):
    errors.append("page declares noindex in robots/googlebot meta")
with open(filename + ".headers", encoding="utf-8") as headers:
    if any(
        line.lower().startswith("x-robots-tag:") and "noindex" in line.lower()
        for line in headers
    ):
        errors.append("response declares noindex in X-Robots-Tag")

if errors:
    for error in errors:
        print("WARN: " + error, file=sys.stderr)
    sys.exit(1)
print("PASS: indexable metadata and canonical for " + expected)
PY
}

# Before the main-branch deployment, live SEO files may still reflect the
# previous Worker release. Require exact contents only after deployment.
seo_fail=0
verify_indexing "$tmp/home" "$SITE/" || seo_fail=1
verify_indexing "$tmp/docs" "$SITE/docs" || seo_fail=1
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
