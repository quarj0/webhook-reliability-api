"""The new metrics endpoints preserve the actual signed workspace-session boundary."""

from urllib.parse import parse_qs, urlencode, urlsplit

import pytest

from apps.webhooks.models import Endpoint
from tests import test_saml_workspace_login as saml_fixture

configured = saml_fixture.configured


@pytest.mark.django_db
def test_signed_saml_session_can_read_only_its_scoped_destination_metrics(configured, tmp_path):
    _, _, own, other, _, _, _, _, _ = configured
    client, acs, payload = saml_fixture._start_and_sign(configured, tmp_path)
    start = client.post(
        acs, urlencode(payload), content_type="application/x-www-form-urlencoded", secure=True,
    )
    assert start.status_code == 302
    challenge = parse_qs(urlsplit(start["Location"]).fragment)["challenge"][0]
    complete = saml_fixture._complete(client, challenge)
    assert complete.status_code == 200
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {complete.data['token']}")
    own_endpoint = Endpoint.objects.create(project=own, name="Own", url="https://example.com")
    other_endpoint = Endpoint.objects.create(project=other, name="Other", url="https://example.com")
    own_root = f"/control/v2/projects/{own.pk}/"
    other_root = f"/control/v2/projects/{other.pk}/"
    response = client.get(own_root + "destinations/observability/", {
        "destination": str(own_endpoint.pk),
    })
    assert response.status_code == 200, response.data
    assert [row["destination"] for row in response.data["results"]] == [str(own_endpoint.pk)]
    assert client.get(own_root + "delivery-throughput/").status_code == 200
    assert client.get(own_root + "destinations/observability/", {
        "destination": str(other_endpoint.pk),
    }).status_code == 404
    # This principal also belongs to the second workspace. Its SAML session
    # nevertheless cannot read that workspace's real project/destination.
    assert client.get(other_root + "delivery-throughput/").status_code == 403
    assert client.get(other_root + "destinations/observability/", {
        "destination": str(other_endpoint.pk),
    }).status_code == 403
