"""Actual signed SAML login can dispatch Studio only inside its exact workspace."""

import base64
import json
from urllib.parse import parse_qs, urlencode, urlsplit
from uuid import uuid4

import httpx
import pytest

from apps.controlplane.models import UserPublicIdentity
from apps.destinations.go_studio_session import CONTRACT, _exchange
from apps.webhooks.models import Endpoint
from tests import test_saml_workspace_login as saml_fixture
from tests.test_go_studio_session import FIXTURE_ROOT, PUBLIC

configured = saml_fixture.configured


@pytest.fixture(autouse=True)
def studio_root(settings):
    # Establish the deployment root before MFA credentials are encrypted.
    settings.SECRET_KEY = FIXTURE_ROOT


@pytest.mark.django_db
def test_signed_saml_native_studio_is_confined_to_workspace(
    configured, tmp_path, settings, monkeypatch,
):
    workspace, _, own, other, owner, _, _, manager, binding = configured
    settings.GO_STUDIO_PRIVATE_ORIGIN = "http://hookstride-go-dashboard:8092"
    for project in (own, other):
        project.django_admission_epoch = uuid4()
        project.save(update_fields=["django_admission_epoch"])
    own_destination = Endpoint.objects.create(
        project=own, name="Own HTTP", url="https://receiver.example.invalid",
    )
    other_destination = Endpoint.objects.create(
        project=other, name="Other HTTP", url="https://other.example.invalid",
    )
    client, acs, payload = saml_fixture._start_and_sign(configured, tmp_path)
    start = client.post(
        acs, urlencode(payload), content_type="application/x-www-form-urlencoded", secure=True,
    )
    assert start.status_code == 302
    challenge = parse_qs(urlsplit(start["Location"]).fragment)["challenge"][0]
    complete = saml_fixture._complete(client, challenge)
    assert complete.status_code == 200 and complete.data["token"].startswith("whrsam_")
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {complete.data['token']}")
    calls = []
    revoke_during_capability = [False]
    request_id, event_id = str(uuid4()), str(uuid4())
    draft = {
        "request_id": request_id, "workflow": "test_studio_v1",
        "event_type": "fixture.saml", "payload_json": '{"safe":true}',
    }
    scope = {
        "project": str(own.pk), "workspace": str(workspace.pk),
        "destination": str(own_destination.pk), "handoff": str(own.django_admission_epoch),
    }

    def go(request):
        PUBLIC.verify(
            base64.urlsafe_b64decode(request.headers["X-Hookstride-Studio-Signature"] + "=="),
            request.content,
        )
        command = json.loads(request.content)
        assert {key: command[key] for key in scope} == scope
        assert command["contract"] == CONTRACT
        assert request.url.host == "hookstride-go-dashboard"
        calls.append(command["action"])
        reply = {"contract": CONTRACT, **scope, "generation": 19}
        if command["action"] != "capability":
            assert command["generation"] == 19 and command["request_id"] == request_id
            reply.update(id=event_id, request_id=request_id, event_type=command["event_type"])
        return httpx.Response(
            200 if command["action"] == "capability" else 201,
            headers={"X-Hookstride-Data-Plane": "go"},
            stream=httpx.ByteStream(json.dumps(reply).encode()),
        )

    def paths(project, destination):
        root = f"/control/v2/projects/{project.pk}/destinations/{destination.pk}/go-test/"
        return root + "studio/session/", root + "session/"

    own_studio, own_quick = paths(own, own_destination)
    foreign_studio, foreign_quick = paths(other, other_destination)
    _, wrong_destination = paths(own, other_destination)

    def revoke_after_exchange(*args):
        response = _exchange(*args)
        if revoke_during_capability[0]:
            assert calls[-1] == "capability"
            assert manager.delete(binding, secure=True).status_code == 204
        return response

    with monkeypatch.context() as patched:
        patched.setattr(
            "apps.destinations.go_studio_session._client",
            lambda: httpx.AsyncClient(transport=httpx.MockTransport(go)),
        )
        patched.setattr("apps.destinations.go_studio_session._exchange", revoke_after_exchange)
        client.credentials(
            HTTP_AUTHORIZATION=f"Bearer {complete.data['token']}",
            HTTP_X_HOOKSTRIDE_STUDIO_ACTOR=str(UserPublicIdentity.for_user(owner.user)),
            HTTP_X_HOOKSTRIDE_STUDIO_WORKSPACE=str(workspace.pk),
            HTTP_X_HOOKSTRIDE_PROJECT_ENVIRONMENT="v1:production",
        )
        private_draft = f"/control/v2/projects/{own.pk}/studio-draft/"
        foreign_draft = f"/control/v2/projects/{other.pk}/studio-draft/"
        inputs = {
            "revision": None, "destination": str(own_destination.pk),
            "event_type": "fixture.saml", "payload_json": '{"safe":true}',
        }
        assert client.get(private_draft).status_code == 200
        assert client.put(private_draft, inputs, format="json").status_code == 200
        assert client.get(private_draft).data["draft"]["payload_json"] == inputs["payload_json"]
        assert client.get(foreign_draft).status_code == 403
        assert client.put(foreign_draft, inputs, format="json").status_code == 403
        assert client.get(own_studio).status_code == 200
        assert client.post(own_studio, draft, format="json").status_code == 202
        assert client.get(own_quick).status_code == 200
        assert client.post(own_quick, {"request_id": request_id}, format="json").status_code == 202
        assert calls == [
            "capability", "capability", "dispatch", "capability", "capability", "quick",
        ]
        # The same principal also belongs to the foreign workspace; its
        # SAML session does not grant either foreign project or destination.
        for url, body in (
            (foreign_studio, draft), (foreign_quick, {"request_id": request_id}),
        ):
            assert client.get(url).status_code == 403
            assert client.post(url, body, format="json").status_code == 403
        assert client.get(wrong_destination).status_code == 404
        denied = client.post(wrong_destination, {"request_id": request_id}, format="json")
        assert denied.status_code == 404
        revoke_during_capability[0] = True
        stale = client.get(own_studio)
        assert stale.status_code in (401, 403)
        assert "dispatch" not in stale.data
        assert client.post(own_studio, draft, format="json").status_code in (401, 403)
        assert client.get(private_draft).status_code in (401, 403)
        assert client.put(private_draft, inputs, format="json").status_code in (401, 403)
        assert len(calls) == 7
