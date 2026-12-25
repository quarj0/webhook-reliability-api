"""Runtime diagnostics must not certify a worker that can bypass its proxy."""

from unittest.mock import patch
from urllib.parse import urlsplit

import httpx
import pytest

from deploy.egress import smoke_check


@pytest.mark.parametrize("production", [False, True])
def test_direct_connectivity_fails_the_security_check(production):
    proxied = []

    def get(url, **kwargs):
        assert kwargs["trust_env"] is False
        if "proxy" not in kwargs:
            return httpx.Response(200)  # Realistic worker network bypass.
        proxied.append((url, kwargs["proxy"]))
        if url == "https://example.com/":
            return httpx.Response(200)
        return httpx.Response(400 if urlsplit(url).hostname == "::1" else 403)

    argv = ["smoke_check.py", "--production"] if production else ["smoke_check.py"]
    with (
        patch("sys.argv", argv),
        patch.object(smoke_check.httpx, "get", side_effect=get),
        pytest.raises(AssertionError, match="bypassed Squid"),
    ):
        smoke_check.main()

    expected = "http://10.240.242.3:3128" if production else "http://10.240.241.3:3128"
    assert {proxy for _, proxy in proxied} == {expected}
    # These are exact recorded destinations, not a substring/hostname authorization rule.
    assert sum(url == "https://169.254.169.254/" for url, _ in proxied) == 1
    assert sum(url == "https://example.com:8443/" for url, _ in proxied) == (0 if production else 1)


def test_production_profile_requires_public_proxy_connectivity_and_direct_denial(capsys):
    def get(url, **kwargs):
        if "proxy" not in kwargs:
            raise httpx.ConnectTimeout("Direct test connection blocked")
        assert kwargs["proxy"] == "http://10.240.242.3:3128"
        return httpx.Response(200 if url == "https://example.com/" else 403)

    with patch("sys.argv", ["smoke_check.py", "--production"]), patch.object(
        smoke_check.httpx, "get", side_effect=get
    ):
        smoke_check.main()
    assert "PASS: public HTTPS via Squid" in capsys.readouterr().out
