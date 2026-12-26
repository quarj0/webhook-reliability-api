"""Read-only production v2 release gate. Only invoked for tagged CLI >=1.3 releases."""
import json
import urllib.error
import urllib.request

URL = "https://api.hookstride.com/api/v2/health/"
EXPECTED = {"status": "ok", "runtime": "go", "api_version": "v2"}
SANITIZED = {"status": "ok", "api_version": "v2"}


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def verify():
    request = urllib.request.Request(URL, headers={"Accept": "application/json", "Cache-Control": "no-cache"})
    try:
        opener = urllib.request.build_opener(NoRedirect, urllib.request.ProxyHandler({}))
        with opener.open(request, timeout=15) as response:
            if response.status != 200 or response.geturl() != URL:
                raise RuntimeError("Canonical production API v2 is not ready.")
            data = response.read(8193)
            if len(data) > 8192:
                raise RuntimeError("Canonical production API v2 readiness receipt is invalid.")
            body = json.loads(data)
            marker = response.headers.get("X-Hookstride-Data-Plane")
            # A legacy implementation marker must match. The sanitized
            # contract is sufficient only at this fixed, certificate-verified
            # canonical HTTPS URL, with no contradictory legacy marker.
            if not ((body == EXPECTED and marker == "go") or
                    (body == SANITIZED and marker in (None, "go"))):
                raise RuntimeError("Canonical production API v2 readiness receipt is invalid.")
    except (urllib.error.URLError, ValueError, RecursionError):
        raise RuntimeError("Canonical production API v2 readiness is not verified.") from None


if __name__ == "__main__":
    verify()
    print("Verified canonical production API v2 readiness.")
