"""A real workspace SAML login may annotate only its own newly issued token."""

from urllib.parse import parse_qs, urlencode, urlsplit

import pytest
from django.test import override_settings

from apps.controlplane.models import ControlToken
from tests import test_saml_workspace_login as saml_fixture
from tests.test_login_session_metadata import ATTEST, KEY, signed_post

configured = saml_fixture.configured


@pytest.mark.django_db
@override_settings(HOOKSTRIDE_LOGIN_METADATA_SECRET=KEY)
def test_signed_saml_can_annotate_current_token_without_global_session_access(configured, tmp_path):
    client, acs, payload = saml_fixture._start_and_sign(configured, tmp_path)
    start = client.post(
        acs, urlencode(payload), content_type="application/x-www-form-urlencoded", secure=True,
    )
    assert start.status_code == 302
    challenge = parse_qs(urlsplit(start["Location"]).fragment)["challenge"][0]
    completed = saml_fixture._complete(client, challenge)
    assert completed.status_code == 200
    raw = completed.data["token"]
    token = ControlToken.objects.get(login_method="saml", prefix=raw.split("_", 2)[1])
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {raw}")
    assert signed_post(client, "f" * 64).status_code == 403
    assert signed_post(client, token.token_hash, ip="1.1.1.1").status_code == 204
    token.refresh_from_db()
    assert token.login_ip == "1.1.1.1"
    assert token.login_device == "Chrome on Windows"
    assert client.get(ATTEST).status_code == 403
    assert client.get("/control/v2/security/sessions/").status_code == 403
