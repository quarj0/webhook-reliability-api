"""Read-only production v2 release gate. Only invoked for tagged CLI >=1.3 releases."""
import json
import urllib.error
import urllib.request

URL = "https://api.hookstride.com/api/v2/health/"
DEV_URL = "https://api-dev.hookstride.com/api/v2/health/"
API_ORIGINS = ("https://api.hookstride.com", "https://api-dev.hookstride.com")
BROWSER_URLS = (
    "https://hookstride.com/cli/authorize",
    "https://hookstride-dev.quarjoba.workers.dev/cli/authorize",
)
DEVICE_PATHS = {
    "start": 405, "poll": 405, "inspect": 401, "decide": 401,
}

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


def _no_store(headers):
    return "no-store" in {item.strip().lower() for item in headers.get(
        "Cache-Control", "",
    ).split(",")}


def verify_device_route(origin, route, expected):
    if origin not in API_ORIGINS or DEVICE_PATHS.get(route) != expected:
        raise RuntimeError("Invalid canonical CLI authorization probe.")
    url = f"{origin}/control/v2/auth/cli/device/{route}/"
    request = urllib.request.Request(
        url, headers={"Accept": "application/json", "Cache-Control": "no-cache"}, method="GET",
    )
    opener = urllib.request.build_opener(NoRedirect, urllib.request.ProxyHandler({}))
    try:
        with opener.open(request, timeout=15):
            raise RuntimeError("CLI authorization route did not reject the read-only probe.")
    except urllib.error.HTTPError as response:
        with response:
            try:
                body = response.read(8193)
                allow = {value.strip().upper() for value in response.headers.get(
                    "Allow", "",
                ).split(",")}
                detail = json.loads(body)
                if (
                    response.code != expected or response.geturl() != url
                    or not _no_store(response.headers) or len(body) > 8192
                    or not response.headers.get("Content-Type", "").startswith("application/json")
                    or "POST" not in allow or "GET" in allow
                    or not isinstance(detail, dict) or not isinstance(detail.get("detail"), str)
                    or (expected == 401 and response.headers.get("WWW-Authenticate") != "Bearer")
                ):
                    raise RuntimeError("CLI authorization route readiness is not verified.")
            except (ValueError, RecursionError) as exc:
                raise RuntimeError("CLI authorization route readiness is not verified.") from exc
    except urllib.error.URLError:
        raise RuntimeError("CLI authorization route readiness is not verified.") from None


def verify_browser_page(url):
    if url not in BROWSER_URLS:
        raise RuntimeError("Invalid canonical CLI browser authorization probe.")
    request = urllib.request.Request(
        url, headers={"Accept": "text/html", "Cache-Control": "no-cache"}, method="GET",
    )
    try:
        opener = urllib.request.build_opener(NoRedirect, urllib.request.ProxyHandler({}))
        with opener.open(request, timeout=15) as response:
            body = response.read(2_097_153)
            if (
                response.status != 200 or response.geturl() != url
                or not _no_store(response.headers) or len(body) > 2_097_152
                or not response.headers.get("Content-Type", "").startswith("text/html")
                or b"Authorize Hookstride CLI" not in body
                or b"CLI authorization" not in body
            ):
                raise RuntimeError("Canonical CLI browser page readiness is not verified.")
    except urllib.error.URLError:
        raise RuntimeError("Canonical CLI browser page readiness is not verified.") from None


def verify():
    for url in (URL, DEV_URL):
        verify_one(url)
    for origin in API_ORIGINS:
        for route, expected in DEVICE_PATHS.items():
            verify_device_route(origin, route, expected)
    for url in BROWSER_URLS:
        verify_browser_page(url)


if __name__ == "__main__":
    verify()
    print("Verified canonical API v2 and browser CLI authorization readiness in both environments.")
