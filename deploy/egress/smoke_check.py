"""Live Squid ACL smoke tests from a container on the isolated egress network.

This checks security properties at runtime, not only parsing squid.conf.
Execute as worker IP 10.240.241.2 and optionally as an unauthorized client.
"""

import sys

import httpx

PROXY = "http://10.240.241.3:3128"


def status_through_proxy(url):
    try:
        response = httpx.get(
            url, proxy=PROXY, trust_env=False, timeout=15, follow_redirects=False
        )
    except httpx.ProxyError as exc:
        if "403" in str(exc):
            return 403
        if "400" in str(exc):
            return 400
        raise
    return response.status_code


def main():
    if "--unauthorized-client" in sys.argv:
        code = status_through_proxy("https://example.com/")
        assert code == 403, f"Proxy allowed unauthorized client: {code}"
        print("PASS: non-worker cannot use Squid")
        return

    for url in (
        "https://127.0.0.1/",
        "https://10.0.0.1/",
        "https://169.254.169.254/",
        "https://192.168.1.1/",
        "http://example.com/",
        "https://example.com:8443/",
    ):
        code = status_through_proxy(url)
        assert code == 403, f"Proxy failed to reject {url}: {code}"
        print("PASS: denied", url)

    # Squid may reject a bracketed IPv6 CONNECT authority as malformed (400)
    # before its private-IP ACL produces a 403. Both block the connection.
    ipv6_status = status_through_proxy("https://[::1]/")
    assert ipv6_status in (400, 403), f"IPv6 loopback accepted: {ipv6_status}"
    print("PASS: denied IPv6 loopback", ipv6_status)

    code = status_through_proxy("https://example.com/")
    assert code == 200, f"Proxy failed to reach public HTTPS destination: {code}"
    print("PASS: public HTTPS via Squid")

    try:
        httpx.get("https://example.com/", timeout=4, trust_env=False)
    except httpx.RequestError:
        print("PASS: direct worker Internet access is blocked")
    else:
        raise AssertionError("Worker bypassed Squid via direct Internet access")


if __name__ == "__main__":
    main()
