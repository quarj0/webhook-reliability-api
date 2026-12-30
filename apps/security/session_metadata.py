"""Minimal sign-in metadata. IPs and user-agent hints are not authentication factors."""

from ipaddress import ip_address


def normalized_ip(value):
    if not isinstance(value, str) or len(value) > 45 or "%" in value:
        return None
    try:
        address = ip_address(value)
    except ValueError:
        return None
    return str(getattr(address, "ipv4_mapped", None) or address)


def public_visitor_ip(value):
    """Do not present internal, shared, reserved or Worker intermediary IPs as visitors."""
    normalized = normalized_ip(value)
    if normalized is None:
        return None
    address = ip_address(normalized)
    if (
        not address.is_global or address.is_multicast or address.is_reserved
        or address == ip_address("2a06:98c0:3600::103")
    ):
        return None
    return normalized


def device_hint(value):
    # Store a coarse, allowlisted label, never a raw user-agent or fingerprint.
    if not isinstance(value, str) or not 1 <= len(value) <= 512:
        return None
    if any(not 32 <= ord(char) <= 126 for char in value):
        return None
    ua = value.lower()
    if "hookstride-cli" in ua:
        browser = "Hookstride CLI"
    elif any(marker in ua for marker in ("edg/", "edga/", "edgios/")):
        browser = "Edge"
    elif any(marker in ua for marker in ("opr/", "opios/")):
        browser = "Opera"
    elif "samsungbrowser/" in ua:
        browser = "Samsung Internet"
    elif any(marker in ua for marker in ("chrome/", "crios/", "chromium/")):
        browser = "Chrome"
    elif "firefox/" in ua or "fxios/" in ua:
        browser = "Firefox"
    elif "safari/" in ua and "version/" in ua:
        browser = "Safari"
    else:
        browser = None

    if any(marker in ua for marker in ("iphone", "ipad", "ipod")):
        os = "iOS/iPadOS"
    elif "android" in ua:
        os = "Android"
    elif "windows" in ua:
        os = "Windows"
    elif "macintosh" in ua or "mac os x" in ua:
        os = "macOS"
    elif "linux" in ua:
        os = "Linux"
    else:
        os = None
    if browser and os:
        return f"{browser} on {os}"
    return browser or os


def api_login_metadata(request):
    if request is None:
        return {}
    # REMOTE_ADDR is normalized only by TrustedClientIPMiddleware. Do not use
    # forwarded headers here. An API peer may be an intermediary, not a browser.
    ip = normalized_ip(request.META.get("REMOTE_ADDR"))
    device = device_hint(request.META.get("HTTP_USER_AGENT"))
    return {
        "login_ip": ip, "login_device": device,
        "login_metadata_source": "api_peer" if ip or device else None,
    }
