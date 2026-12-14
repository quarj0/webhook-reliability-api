"""Live Squid ACL smoke tests from a container on the isolated egress network.

This checks security properties at runtime, not only parsing squid.conf.
Execute as the staging worker, or pass --production for production's separate
proxy and legacy port policy. This is read-only: it never changes networking.
Production's external DB topology needs a separate firewall inspection.
"""

import sys

import httpx

PROXY = "http://10.240.241.3:3128"


def status_through_proxy(url, proxy=PROXY):
    try:
        response = httpx.get(
            url, proxy=proxy, trust_env=False, timeout=15, follow_redirects=False
        )
    except httpx.ProxyError as exc:
        if "403" in str(exc):
            return 403
        if "400" in str(exc):
            return 400
        raise
    return response.status_code


def main():
    production = "--production" in sys.argv
    proxy = "http://10.240.242.3:3128" if production else PROXY
    if "--unauthorized-client" in sys.argv:
        code = status_through_proxy("https://example.com/", proxy)
        assert code == 403, f"Proxy allowed unauthorized client: {code}"
        print("PASS: non-worker cannot use Squid")
        return

    denied_urls = [
        "https://127.0.0.1/",
        "https://10.0.0.1/",
        "https://169.254.169.254/",
        "https://192.168.1.1/",
        "http://example.com/",
    ]
    # Production explicitly retains public custom ports for existing receivers.
    # Do not misreport that policy as a failed private-address restriction.
    if not production:
        denied_urls.append("https://example.com:8443/")
    for url in denied_urls:
        code = status_through_proxy(url, proxy)
        assert code == 403, f"Proxy failed to reject {url}: {code}"
        print("PASS: denied", url)

    # Squid may reject a bracketed IPv6 CONNECT authority as malformed (400)
    # before its private-IP ACL produces a 403. Both block the connection.
    ipv6_status = status_through_proxy("https://[::1]/", proxy)
    assert ipv6_status in (400, 403), f"IPv6 loopback accepted: {ipv6_status}"
    print("PASS: denied IPv6 loopback", ipv6_status)

    code = status_through_proxy("https://example.com/", proxy)
    assert code == 200, f"Proxy failed to reach public HTTPS destination: {code}"
    print("PASS: public HTTPS via Squid")

    try:
        httpx.get("https://example.com/", timeout=4, trust_env=False)
    except httpx.RequestError:
        print("PASS: direct worker Internet access is blocked")
    else:
        raise AssertionError(
            "Worker bypassed Squid via direct Internet access. Inspect the firewall; "
            "do not detach production networks needed for its external database."
        )


if __name__ == "__main__":
    main()
