"""Read-only production v2 release gate. Only invoked for tagged CLI >=1.3 releases."""
import json
import urllib.error
import urllib.request

URL = "https://api.hookstride.com/api/v2/health/"
DEV_URL = "https://api-dev.hookstride.com/api/v2/health/"
EXPECTED = {"status": "ok", "runtime": "go", "api_version": "v2"}
SANITIZED = {"status": "ok", "api_version": "v2"}


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def verify_one(url):
    request = urllib.request.Request(url, headers={"Accept": "application/json", "Cache-Control": "no-cache"})
    try:
        opener = urllib.request.build_opener(NoRedirect, urllib.request.ProxyHandler({}))
        with opener.open(request, timeout=15) as response:
            if response.status != 200 or response.geturl() != url:
                raise RuntimeError("Canonical API v2 is not ready.")
            data = response.read(8193)
            if len(data) > 8192:
                raise RuntimeError("Canonical API v2 readiness receipt is invalid.")
            body = json.loads(data)
            marker = response.headers.get("X-Hookstride-Data-Plane")
            # Both public contracts are accepted only at a fixed,
            # certificate-verified canonical TLS endpoint. Phase 1 removes the
            # implementation header while retaining the legacy body; phase 2
            # removes the runtime body field after compatible clients ship.
            if body not in (EXPECTED, SANITIZED) or marker not in (None, "go"):
                raise RuntimeError("Canonical API v2 readiness receipt is invalid.")
    except (urllib.error.URLError, ValueError, RecursionError):
        raise RuntimeError("Canonical API v2 readiness is not verified.") from None


def verify():
    for url in (URL, DEV_URL):
        verify_one(url)


if __name__ == "__main__":
    verify()
    print("Verified canonical production and development API v2 readiness.")
