"""Real signed SAML login cannot broaden route configuration scope."""
from urllib.parse import parse_qs, urlencode, urlsplit

import pytest

from apps.ingress.models import IncomingSource
from apps.webhooks.models import Endpoint
from tests.test_saml_workspace_login import _complete, _start_and_sign
from tests.test_saml_workspace_login import configured as configured


@pytest.mark.django_db
def test_saml_route_configuration_scope(configured, tmp_path, settings):
    settings.WEBHOOK_INGRESS_ENABLED = True
    settings.WEBHOOK_INGRESS_ENCRYPTION_KEY = (
        "YWFhYWFhYWFhYWFhYWFhYWFhYWFhYWFhYWFhYWFhYWE="
    )
    _, _, own, other, *_ = configured
    client, acs, payload = _start_and_sign(configured, tmp_path)
    response = client.post(
        acs, urlencode(payload), content_type="application/x-www-form-urlencoded", secure=True,
    )
    challenge = parse_qs(urlsplit(response["Location"]).fragment)["challenge"][0]
    token = _complete(client, challenge).data["token"]
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {token}")
    source = IncomingSource.objects.create(
        project=own, provider="custom", routing="rules", name="Fixture",
        signing_secret="fixture-only-saml-secret",
    )
    endpoint = Endpoint.objects.create(project=own, name="Fixture", url="https://example.test")
    path = f"/control/v2/projects/{own.pk}/incoming/route-lifecycle/"
    data = {
        "source": str(source.pk), "endpoint": str(endpoint.pk),
        "event_pattern": "*", "conditions": {},
    }
    assert client.get(path).status_code == 200
    assert client.post(
        path.replace(str(own.pk), str(other.pk)), data, format="json",
    ).status_code == 403
    created = client.post(path, data, format="json")
    assert created.status_code == 201, created.data
    detail = path + created.data["id"] + "/"
    edit = {
        "expected_revision": created.data["publication"]["revision"],
        "conditions": {}, "event_pattern": "order.*", "is_active": True,
    }
    assert client.patch(
        detail.replace(str(own.pk), str(other.pk)), edit, format="json",
    ).status_code == 403
    updated = client.patch(detail, edit, format="json")
    assert updated.status_code == 200, updated.data
    revision = {"expected_revision": updated.data["publication"]["revision"]}
    assert client.delete(
        detail.replace(str(own.pk), str(other.pk)), revision, format="json",
    ).status_code == 403
    assert client.delete(detail, revision, format="json").status_code == 200
