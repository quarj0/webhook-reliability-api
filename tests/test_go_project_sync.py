import base64
import json
import os
import socket
import sqlite3
import subprocess
import threading
import time
from datetime import timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import StringIO
from queue import SimpleQueue
from types import SimpleNamespace
from urllib.parse import urlsplit
from uuid import uuid4

import httpx
import psycopg
import pytest
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import connection
from django.utils import timezone
from rest_framework.test import APIClient

from apps.controlplane.go_delivery_sync import seal_destinations
from apps.controlplane.go_history_key import history_key_digest
from apps.controlplane.go_project_sync import (
    ENVIRONMENT_UNAVAILABLE,
    read_configuration,
    read_locked_configuration,
)
from apps.controlplane.models import AccountMembership, ControlToken, ProjectSubscription
from apps.controlplane.serializers import ControlProjectSerializer
from apps.destinations.auto_replay import eligible_for_auto_replay, replay_epochs
from apps.ingress import control_api
from apps.ingress.models import EndpointDeliveryContract
from apps.projects.creation import create_project
from apps.webhooks.models import Account, APIKey, Endpoint, Project, UsageMonthly
from apps.webhooks.serializers import EventSerializer
from ops.reliability.receiver import PROBE_EVENT
from tests.go_delivery_fixture import RECEIVER_HOST, signed_receiver_proxy


@pytest.fixture
def staging_project(transactional_db):
    def create():
        slug = str(uuid4())
        return Project.objects.create(
            account=Account.objects.create(name="Staging account", slug=slug),
            name="Staging project",
            slug=slug,
            monthly_event_quota=1,
        )

    return create


@pytest.mark.django_db(transaction=True)
def test_source_scope_and_eligibility(staging_project):
    project = staging_project()
    another_project = staging_project()
    key, raw = APIKey.issue(project=project, name="Active")
    key.expires_at = timezone.now() + timedelta(minutes=2)
    key.save(update_fields=["expires_at"])
    revoked, _ = APIKey.issue(project=project, name="Revoked")
    revoked.revoke()
    APIKey.issue(project=another_project, name="Other")
    dest = Endpoint.objects.create(project=project, url="https://example.com", name="Active")
    Endpoint.objects.create(
        project=project, url="https://example.com", name="Disabled", is_active=False
    )
    Endpoint.objects.create(project=another_project, url="https://example.com", name="Other")

    config = read_configuration(project.id)
    assert config.disabled_reason is None
    assert config.environment == Project.Environment.PRODUCTION
    assert config.limit == 1
    # APIKey.issue produces random opaque delivery credentials, not passwords.
    # Verify model authentication independently, then test the exact stored digest
    # crossing the Django–Go boundary without changing the digest protocol.
    assert key.matches(raw)
    assert config.keys == ((bytes.fromhex(key.key_hash), key.expires_at),)
    assert config.key_scopes == {bytes.fromhex(key.key_hash): None}
    assert config.destinations == ((dest.id, dest.name),)
    assert read_configuration(uuid4()).disabled_reason

    project.account.is_active = False
    project.account.save(update_fields=["is_active"])
    assert read_configuration(project.id).disabled_reason
    project.account.is_active = True
    project.account.save(update_fields=["is_active"])
    usage = UsageMonthly.objects.create(
        project=project, period_start=timezone.localdate().replace(day=1), events_ingested=1
    )
    assert read_configuration(project.id).disabled_reason
    usage.delete()
    ProjectSubscription.objects.create(project=project, plan_code="flex", provider="direct")
    assert read_configuration(project.id).disabled_reason


@pytest.mark.django_db(transaction=True)
def test_polling_configuration_keeps_http_sealing_disjoint(staging_project):
    if connection.vendor != "postgresql":
        pytest.skip("Requires a transactional disposable PostgreSQL schema.")
    project, foreign = staging_project(), staging_project()
    Project.objects.filter(pk__in=[project.pk, foreign.pk]).update(django_admission_epoch=uuid4())
    project.refresh_from_db()
    foreign.refresh_from_db()
    http = Endpoint.objects.create(project=project, url="https://example.com", name="push")
    polling = Endpoint.objects.create(
        project=project, url="", name="pull", transport=Endpoint.Transport.POLLING,
        auto_replay_epoch=None, auto_replay_preference=False,
    )
    Endpoint.objects.create(
        project=foreign, url="", name="foreign", transport=Endpoint.Transport.POLLING,
        auto_replay_epoch=None, auto_replay_preference=False,
    )
    config = read_locked_configuration(project.pk, b"x" * 32, None, fleet=True)
    assert config.disabled_reason is None
    assert config.destinations == ((http.pk, http.name),)
    assert config.polling_destinations == ((polling.pk, polling.name),)
    assert [key for key, _ in config.delivery] == [http.pk]
    assert read_locked_configuration(project.pk, None, None).disabled_reason


@pytest.mark.parametrize("fleet", [False, True])
def test_nonproduction_configuration_fails_closed_before_key_or_quota_read(monkeypatch, fleet):
    project = SimpleNamespace(environment=Project.Environment.TESTING)
    queryset = SimpleNamespace(first=lambda: project)
    monkeypatch.setattr(
        Project.objects, "filter",
        lambda **kwargs: SimpleNamespace(only=lambda *fields: queryset),
    )
    config = read_locked_configuration(uuid4(), None, None, fleet=fleet)
    assert config.disabled_reason == ENVIRONMENT_UNAVAILABLE
    assert config.keys == ()
    assert config.destinations == ()
    assert config.inbound == ()
    assert config.limit == 0


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize(
    ("project_quota", "expected"), [(None, 1000), (1000, 1000), (5000, 1000), (200, 200)]
)
def test_pilot_sync_uses_effective_free_workspace_quota(
    settings, project_quota, expected
):
    settings.CONTROL_DEFAULT_EVENT_QUOTA = 1000
    account = Account.objects.create(name="Go pilot", slug="go-pilot")
    project = create_project(account_id=account.id, name="Smoke", slug="smoke")
    if project.monthly_event_quota != project_quota:
        project.monthly_event_quota = project_quota
        project.save(update_fields=["monthly_event_quota"])

    config = read_configuration(project.id)

    assert config.disabled_reason is None
    assert config.limit == expected


@pytest.mark.django_db(transaction=True)
def test_pilot_workspace_allows_only_unused_free_archived_siblings(staging_project):
    project = staging_project()
    sibling = Project.objects.create(
        account=project.account, name="Old staging project", slug="old-staging",
        monthly_event_quota=1000,
    )
    subscription = ProjectSubscription.objects.create(
        project=sibling, provider="direct", plan_code="free",
    )
    assert "another active Django project" in read_configuration(project.id).disabled_reason

    sibling.is_active = False
    sibling.save(update_fields=["is_active"])
    assert read_configuration(project.id).disabled_reason is None

    usage = UsageMonthly.objects.create(
        project=sibling, period_start=timezone.localdate().replace(day=1), events_ingested=1,
    )
    assert "has intake usage" in read_configuration(project.id).disabled_reason
    usage.delete()

    subscription.plan_code = "flex"
    subscription.save(update_fields=["plan_code"])
    assert "has a paid plan" in read_configuration(project.id).disabled_reason


@pytest.fixture
def go_intake(monkeypatch):
    binary = os.environ.get("HOOKSTRIDE_DATA_PLANE_TEST_BINARY")
    dsn = os.environ.get("HOOKSTRIDE_DATA_PLANE_TEST_DATABASE_URL")
    if not binary or not dsn:
        pytest.skip("Set the Go fixture binary and local database URL for cross-runtime tests.")
    url = urlsplit(dsn)
    assert url.hostname == "127.0.0.1"
    assert url.path == "/hookstride_data_plane_test"
    monkeypatch.setenv("HOOKSTRIDE_DATA_PLANE_SYNC_DATABASE_URL", dsn)
    env = {**os.environ, "HOOKSTRIDE_DATA_PLANE_DATABASE_URL": dsn}
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        addr = f"127.0.0.1:{listener.getsockname()[1]}"
    env["HOOKSTRIDE_DATA_PLANE_LISTEN_ADDR"] = addr
    subprocess.run([binary, "init-schema"], env=env, check=True, timeout=15)
    mode = "serve-public-ingress" if env.get("HOOKSTRIDE_TEST_PUBLIC_INGRESS") else "serve"
    process = subprocess.Popen([binary, mode], env=env)
    try:
        with httpx.Client(base_url=f"http://{addr}", trust_env=False, timeout=2) as client:
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline and process.poll() is None:
                try:
                    health = client.get("/health/")
                except httpx.ConnectError:
                    time.sleep(0.05)
                    continue
                assert health.is_success and health.json()["runtime"] == "go"
                yield client, dsn
                return
            pytest.fail("Go intake failed to start.")
    finally:
        if process.poll() is None:
            process.terminate()
        process.wait(timeout=12)


@pytest.mark.django_db(transaction=True)
def test_django_configuration_controls_go_intake(staging_project, go_intake, settings):
    client, dsn = go_intake
    project = staging_project()
    old_key, raw = APIKey.issue(project=project, name="Original")
    endpoint = Endpoint.objects.create(project=project, name="Staging", url="https://example.com")
    other_project = staging_project()
    _, other_raw = APIKey.issue(project=other_project, name="Other")
    other_endpoint = Endpoint.objects.create(
        project=other_project, name="Other", url="https://example.com"
    )
    settings.GO_DELIVERY_PROJECT_ID = str(project.id).upper()
    accidental_django_write = APIClient().post(
        "/api/v1/events/",
        {"endpoint": str(endpoint.id), "event_type": "staging.test", "payload": {}},
        format="json", HTTP_AUTHORIZATION=f"Bearer {raw}",
    )
    assert accidental_django_write.status_code == 409
    assert accidental_django_write.data["code"] == "GO_DELIVERY_REQUIRED"
    call_command("sync_go_project", project=project.id)
    call_command("sync_go_project", project=other_project.id)

    def submit(token, target, idem):
        return client.post(
            "/api/v1/events/",
            headers={"Authorization": f"Bearer {token}", "Idempotency-Key": idem},
            json={"endpoint": str(target.id), "event_type": "staging.test", "payload": {}},
        )

    submission = submit(raw, endpoint, "first")
    assert submission.status_code == 201
    assert set(submission.json()) == set(EventSerializer().fields)
    delivery_path = f"/api/v1/events/{submission.json()['id']}/"
    assert submit(other_raw, endpoint, "cross-project").status_code == 400
    assert submit(other_raw, other_endpoint, "first").status_code == 201
    other_headers = {"Authorization": f"Bearer {other_raw}"}
    assert client.get(delivery_path, headers=other_headers).status_code == 404

    old_key.revoke()
    _, rotated = APIKey.issue(project=project, name="Rotated")
    endpoint.is_active = False
    endpoint.save(update_fields=["is_active"])
    call_command("sync_go_project", project=project.id)
    assert submit(raw, endpoint, "first").status_code == 401
    assert submit(rotated, endpoint, "second").status_code == 400
    duplicate = submit(rotated, endpoint, "first")
    assert duplicate.status_code == 200
    assert duplicate.json()["id"] == submission.json()["id"]
    endpoint.is_active = True
    endpoint.save(update_fields=["is_active"])
    call_command("sync_go_project", project=project.id)
    assert submit(rotated, endpoint, "second").status_code == 429

    headers = {"Authorization": f"Bearer {rotated}"}
    assert client.get(delivery_path, headers=headers).status_code == 200
    assert client.get("/api/v1/delivery-metrics/", headers=headers).status_code == 200
    with psycopg.connect(dsn) as target:
        target.execute(
            """UPDATE hookstride_data.projects SET config_expires_at = now() - interval '1 second'
               WHERE id = %s""",
            (project.id,),
        )
    assert submit(rotated, endpoint, "first").status_code == 401
    assert client.get(delivery_path, headers=headers).status_code == 404
    assert client.get("/api/v1/delivery-metrics/", headers=headers).status_code == 401

    call_command("sync_go_project", project=project.id)
    project.is_active = False
    project.save(update_fields=["is_active"])
    with pytest.raises(CommandError, match="missing or inactive"):
        call_command("sync_go_project", project=project.id)
    assert submit(rotated, endpoint, "first").status_code == 401
    assert submit(other_raw, other_endpoint, "first").status_code == 200


@pytest.mark.django_db(transaction=True)
def test_staging_idle_reconciliation_preserves_fail_closed_admission(
    staging_project, go_intake, monkeypatch,
):
    client, dsn = go_intake
    project = staging_project()
    _, raw = APIKey.issue(project=project, name="Idle test")
    endpoint = Endpoint.objects.create(
        project=project, name="Test", url="https://example.com"
    )
    call_command("sync_go_project", project=project.pk)
    project.is_active = False
    project.save(update_fields=["is_active"])
    call_command("sync_go_project", project=project.pk, allow_idle=True)
    response = client.post(
        "/api/v1/events/",
        headers={"Authorization": f"Bearer {raw}", "Idempotency-Key": "idle"},
        json={"endpoint": str(endpoint.pk), "event_type": "staging.test", "payload": {}},
    )
    assert response.status_code == 401
    unknown = uuid4()
    call_command("sync_go_project", project=unknown, allow_idle=True)
    with psycopg.connect(dsn) as target:
        assert target.execute(
            "SELECT active FROM hookstride_data.projects WHERE id = %s", (project.pk,),
        ).fetchone() == (False,)
        assert target.execute(
            "SELECT id FROM hookstride_data.projects WHERE id = %s", (unknown,),
        ).fetchone() is None

    project.is_active = True
    project.save(update_fields=["is_active"])
    ProjectSubscription.objects.create(project=project, plan_code="flex", provider="direct")
    with pytest.raises(CommandError, match="paid plan"):
        call_command("sync_go_project", project=project.pk, allow_idle=True)

    monkeypatch.delenv("HOOKSTRIDE_GO_DASHBOARD_READ_TOKEN", raising=False)
    monkeypatch.delenv("HOOKSTRIDE_GO_DASHBOARD_READ_TOKENS", raising=False)
    with pytest.raises(CommandError, match="Specify --project"):
        call_command("sync_go_project")
    call_command("sync_go_project", allow_idle=True)


@pytest.mark.django_db(transaction=True)
def test_bounded_multi_project_sync_refreshes_independently(
    staging_project, go_intake, monkeypatch,
):
    _, dsn = go_intake
    first, second = staging_project(), staging_project()
    first_token, second_token = "whdr_" + "11" * 32, "whdr_" + "22" * 32
    projects = f"{first.pk},{second.pk}"
    monkeypatch.setenv("HOOKSTRIDE_GO_DASHBOARD_READ_TOKENS", json.dumps(
        {str(first.pk): first_token, str(second.pk): first_token},
    ))
    with pytest.raises(CommandError, match="distinct private history token"):
        call_command("sync_go_project", projects=projects)
    monkeypatch.setenv("HOOKSTRIDE_GO_DASHBOARD_READ_TOKENS", json.dumps(
        {str(first.pk): first_token, str(second.pk): second_token},
    ))
    unknown = uuid4()
    partial = StringIO()
    call_command("sync_go_project", projects=f"{projects},{unknown}", stderr=partial)
    assert "missing or inactive" in partial.getvalue()
    ProjectSubscription.objects.create(project=first, plan_code="flex", provider="direct")
    partial = StringIO()
    call_command("sync_go_project", projects=projects, stderr=partial)
    assert "paid plan" in partial.getvalue()

    with psycopg.connect(dsn) as target:
        rows = target.execute(
            """SELECT id, active, config_generation
               FROM hookstride_data.projects WHERE id = ANY(%s)""",
            ([first.pk, second.pk],),
        )
        states = {pk: (active, generation) for pk, active, generation in rows}
        assert states == {first.pk: (False, 2), second.pk: (True, 2)}
        assert target.execute(
            """SELECT digest FROM hookstride_data.dashboard_read_keys WHERE project_id = %s""",
            (second.pk,),
        ).fetchone() == (history_key_digest(second_token, second.pk),)


@pytest.mark.django_db(transaction=True)
def test_sync_rolls_back_when_digest_belongs_to_another_project(staging_project, go_intake):
    _, dsn = go_intake
    project = staging_project()
    seed = uuid4()
    key, raw = APIKey.issue(project=project, name="Original")
    assert key.matches(raw)
    digest = bytes.fromhex(key.key_hash)
    with psycopg.connect(dsn) as target:
        target.execute("INSERT INTO hookstride_data.projects (id) VALUES (%s)", (seed,))
        target.execute(
            "INSERT INTO hookstride_data.api_keys (digest, project_id) VALUES (%s, %s)",
            (digest, seed),
        )

    with pytest.raises(CommandError, match="belongs to a different Go project"):
        call_command("sync_go_project", project=project.id)
    with psycopg.connect(dsn) as target:
        assert (
            target.execute(
                "SELECT id FROM hookstride_data.projects WHERE id = %s", (project.id,)
            ).fetchone()
            is None
        )
        assert target.execute(
            "SELECT project_id FROM hookstride_data.api_keys WHERE digest = %s", (digest,)
        ).fetchone() == (seed,)

    with psycopg.connect(dsn) as target:
        target.execute("INSERT INTO hookstride_data.projects (id) VALUES (%s)", (project.id,))
    with pytest.raises(CommandError, match="belongs to a Go-managed fixture"):
        call_command("sync_go_project", project=project.id)


@pytest.mark.django_db(transaction=True)
def test_payload_rollout_seals_v2_only_for_explicit_destination_contracts(
    settings, staging_project,
):
    project = staging_project()
    settings.WEBHOOK_INGRESS_ENABLED = True
    settings.GO_PAYLOAD_CONTRACTS_ENABLED = True
    settings.GO_DASHBOARD_PROJECT_ID = str(project.pk)
    settings.WEBHOOK_INGRESS_ENCRYPTION_KEY = base64.urlsafe_b64encode(b"x" * 32).decode()

    legacy = Endpoint.objects.create(project=project, name="Legacy", url="https://example.com/1")
    default = Endpoint.objects.create(
        project=project, name="Explicit envelope", url="https://example.com/2"
    )
    mapped = Endpoint.objects.create(project=project, name="Mapped", url="https://example.com/3")
    EndpointDeliveryContract.objects.create(endpoint=default)
    mapped_contract = EndpointDeliveryContract(
        endpoint=mapped, payload_format="mapped", field_map={"kind": "event.type"},
        auth_mode="bearer",
    )
    mapped_contract.set_credential("fixture-receiver-token")
    mapped_contract.save()
    key = bytes(range(32))
    cipher = AESGCM(key)

    def decrypt(endpoint, blob, version):
        aad = f"hookstride:go-destination:{version}:{project.id}:{endpoint.id}".encode()
        return json.loads(cipher.decrypt(blob[:12], blob[12:], aad))

    config = read_configuration(project.id, key)
    assert config.disabled_reason is None
    blobs = dict(config.delivery)
    assert decrypt(legacy, blobs[legacy.id], "v1") == {
        "url": legacy.url,
        "secret": legacy.signing_secret,
    }
    assert decrypt(default, blobs[default.id], "v2")["payload_contract"] == {
        "payload_format": "envelope", "field_map": {},
    }
    payload = decrypt(mapped, blobs[mapped.id], "v2")
    assert payload["payload_contract"] == {
        "payload_format": "mapped", "field_map": {"kind": "event.type"},
    }
    assert payload["auth_mode"] == "bearer"
    assert payload["credential"] == "fixture-receiver-token"
    assert b"fixture-receiver-token" not in blobs[mapped.id]
    for endpoint in [default, mapped]:
        with pytest.raises(InvalidTag):
            decrypt(endpoint, blobs[endpoint.id], "v1")
    with pytest.raises(InvalidTag):
        decrypt(legacy, blobs[mapped.id], "v2")

    # A subsequent snapshot with an invalid explicit row cannot emit a v1
    # fallback, even though that destination still has a valid signing key.
    EndpointDeliveryContract.objects.filter(endpoint=mapped).update(payload_format="invalid")
    rejected = read_configuration(project.id, key)
    assert rejected.disabled_reason == "A Go destination delivery contract is invalid."
    assert rejected.delivery == ()


@pytest.mark.django_db(transaction=True)
def test_auto_replay_policy_is_stable_across_reseals_but_bound_to_receiver(staging_project):
    project = staging_project()
    endpoint = Endpoint.objects.create(project=project, name="Replay", url="https://example.com")
    destinations = Endpoint.objects.filter(project_id=project.id)
    key = bytes(range(32))

    def seal():
        return seal_destinations(
            project.id, destinations.values_list(
                "id", "url", "signing_secret_ciphertext", "signing_protocol",
                "standard_signing_secret_ciphertext",
            ), key,
            auto_replay=replay_epochs(destinations, available=True),
        )

    first_blob, first_policy = seal()
    refreshed_blob, refreshed_policy = seal()
    assert dict(first_blob)[endpoint.id] != dict(refreshed_blob)[endpoint.id]
    assert first_policy == refreshed_policy
    assert len(first_policy[endpoint.id]) == 32

    Endpoint.objects.filter(pk=endpoint.pk).update(url="https://example.com/new-receiver")
    _, changed = seal()
    assert changed[endpoint.id] != refreshed_policy[endpoint.id]

    Endpoint.objects.filter(pk=endpoint.pk).update(auto_replay_preference=False)
    _, disabled = seal()
    assert endpoint.id not in disabled


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("paid_plan", ["team", "flex"])
def test_auto_replay_default_and_explicit_off_require_real_commissioning(
    staging_project, settings, paid_plan,
):
    project = staging_project()
    settings.GO_DASHBOARD_PROJECT_ID = str(project.pk)
    settings.HOOKSTRIDE_COMMERCIAL_ENTITLEMENTS_ENABLED = False
    fresh = Endpoint.objects.create(project=project, name="Fresh", url="https://example.com/")
    opted_out = Endpoint.objects.create(
        project=project, name="Off", url="https://example.com/off", auto_replay_enabled=False,
    )
    # An old writer after the migration could still omit the new preference
    # and explicitly send a null epoch; it must not become enrolled.
    legacy = Endpoint.objects.create(
        project=project, name="Legacy", url="https://example.com/legacy", auto_replay_epoch=None,
    )
    assert fresh.auto_replay_preference is None
    assert opted_out.auto_replay_preference is False
    assert opted_out.auto_replay_epoch is None
    assert legacy.auto_replay_preference is None
    destinations = Endpoint.objects.filter(project_id=project.pk)
    assert replay_epochs(destinations, available=True) == {fresh.pk: fresh.auto_replay_epoch}
    assert replay_epochs(destinations, available=False) == {}

    assert eligible_for_auto_replay(project) is False
    result = read_configuration(project.id, bytes(range(32)))
    assert result.disabled_reason is None
    assert not result.delivery_replay_policies
    ProjectSubscription.objects.create(
        project=project, provider="direct", plan_code=paid_plan,
        status=ProjectSubscription.Status.ACTIVE,
        metadata={"flex_credits": 100} if paid_plan == "flex" else {},
    )
    assert eligible_for_auto_replay(project) is False
    assert read_configuration(project.id, bytes(range(32))).disabled_reason == (
        "The Go pilot project has a paid plan."
    )
    user = get_user_model().objects.create_user(username="uncommissioned-recovery")
    AccountMembership.objects.create(account=project.account, user=user, role="developer")
    _, token = ControlToken.issue(
        user=user, name="Fixture", expires_at=timezone.now() + timedelta(minutes=5),
    )
    control = APIClient()
    control.credentials(HTTP_AUTHORIZATION=f"Bearer {token}")
    path = f"/control/v1/projects/{project.id}/destinations/{fresh.id}/"
    destination = control.get(path)
    assert destination.status_code == 200
    assert destination.json()["auto_replay_available"] is False
    assert destination.json()["auto_replay_enabled"] is False
    assert control.patch(path, {"auto_replay_enabled": True}, format="json").status_code == 400
    assert control.patch(path, {"auto_replay_enabled": False}, format="json").status_code == 200
    fresh.refresh_from_db()
    assert fresh.auto_replay_preference is False
    assert fresh.auto_replay_epoch is None


@pytest.mark.django_db(transaction=True)
def test_delivery_projection_encrypts_configuration_and_applies_opt_out(
    staging_project, go_intake, monkeypatch
):
    client, dsn = go_intake
    project = staging_project()
    _, raw = APIKey.issue(project=project, name="Delivery tester")
    endpoint = Endpoint.objects.create(
        project=project, name="Staging", url="https://example.com/webhook?token=fixture"
    )
    key = bytes(range(32))
    monkeypatch.setenv("HOOKSTRIDE_GO_DELIVERY_CONFIG_KEY", base64.b64encode(key).decode())
    call_command("sync_go_project", project=project.id, enable_delivery=True)

    with psycopg.connect(dsn) as target:
        row = target.execute(
            """SELECT config FROM hookstride_data.destination_delivery
               WHERE project_id = %s AND destination_id = %s AND expires_at > now()""",
            (project.id, endpoint.id),
        ).fetchone()
    blob = row[0]
    assert endpoint.url.encode() not in blob
    assert endpoint.signing_secret.encode() not in blob
    aad = f"hookstride:go-destination:v1:{project.id}:{endpoint.id}".encode()
    assert json.loads(AESGCM(key).decrypt(blob[:12], blob[12:], aad)) == {
        "url": endpoint.url,
        "secret": endpoint.signing_secret,
    }

    headers = {"Authorization": f"Bearer {raw}"}
    accepted = client.post(
        "/api/v1/events/",
        headers=headers,
        json={"endpoint": str(endpoint.id), "event_type": "staging.test", "payload": {}},
    )
    assert accepted.status_code == 201
    event_id = accepted.json()["id"]
    proxy_requests = SimpleQueue()

    class DenyProxy(BaseHTTPRequestHandler):
        def do_CONNECT(self):
            proxy_requests.put(self.path)
            self.send_response(403)
            self.end_headers()

    with ThreadingHTTPServer(("127.0.0.1", 0), DenyProxy) as proxy:
        thread = threading.Thread(target=proxy.serve_forever)
        thread.start()
        with subprocess.Popen(
            [os.environ["HOOKSTRIDE_DATA_PLANE_TEST_BINARY"], "deliver-project"],
            env={
                **os.environ,
                "HOOKSTRIDE_DATA_PLANE_DATABASE_URL": dsn,
                "HOOKSTRIDE_GO_DELIVERY_PROJECT_ID": str(project.id),
                "HOOKSTRIDE_GO_DELIVERY_EGRESS_PROXY": f"http://127.0.0.1:{proxy.server_port}",
            },
        ) as worker:
            try:
                assert proxy_requests.get(timeout=5) == "example.com:443"
                deadline = time.monotonic() + 3
                while time.monotonic() < deadline:
                    event = client.get(f"/api/v1/events/{event_id}/", headers=headers)
                    if event.json()["status"] == "failed":
                        break
                    time.sleep(0.05)
                else:
                    pytest.fail("Go did not persist the egress policy decision.")
            finally:
                worker.terminate()
                proxy.shutdown()
                thread.join()
    with psycopg.connect(dsn) as target:
        assert target.execute(
            "SELECT failure_type FROM hookstride_data.delivery_attempts WHERE event_id = %s",
            (event_id,),
        ).fetchone() == ("network_policy",)

    call_command("sync_go_project", project=project.id)
    with psycopg.connect(dsn) as target:
        assert target.execute(
            """SELECT config, expires_at <= now()
               FROM hookstride_data.destination_delivery WHERE project_id = %s""",
            (project.id,),
        ).fetchone() == (b"", True)

    endpoint.url = "http://example.com"
    endpoint.save(update_fields=["url"])
    with pytest.raises(CommandError, match="needs HTTPS"):
        call_command("sync_go_project", project=project.id, enable_delivery=True)


def test_prefixed_shopify_origin_requires_managed_edge(settings, monkeypatch):
    settings.CACHES = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}
    project = SimpleNamespace(id=uuid4())
    settings.GO_DASHBOARD_PROJECT_ID = str(project.id)
    probe_id = uuid4()
    headers = {"X-Hookstride-Data-Plane": "go"}
    seen = []

    def edge(request):
        seen.append(request)
        return httpx.Response(404, headers=headers)

    with httpx.Client(transport=httpx.MockTransport(edge)) as client:
        monkeypatch.setattr(control_api, "_ingress_edge", client)
        unavailable = f"https://unavailable-{probe_id}.example.test/go"
        settings.GO_INBOUND_ORIGIN = unavailable
        assert control_api.shopify_ingest_origin(project) == ""
        assert str(seen[-1].url) == (
            unavailable.removesuffix("/go")
            + "/ingest/v2/00000000-0000-0000-0000-000000000000/"
        )
        assert seen[-1].method == "POST" and not seen[-1].content
        headers["X-Hookstride-Managed-Ingress"] = "1"
        available = f"https://available-{probe_id}.example.test/go"
        settings.GO_INBOUND_ORIGIN = available + "/"
        assert control_api.shopify_ingest_origin(project) == available
        assert control_api.shopify_ingest_origin(project) == available
        assert control_api.shopify_ingest_origin(SimpleNamespace(id=uuid4())) == ""
        assert len(seen) == 2


@pytest.mark.parametrize("path", ["", "/go/"])
def test_shopify_reuses_managed_public_go_api_origin(settings, monkeypatch, path):
    settings.CACHES = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}
    project = SimpleNamespace(id=uuid4())
    settings.GO_DASHBOARD_PROJECT_ID = str(project.id)
    settings.GO_INBOUND_ORIGIN = ""
    base = f"https://api-{uuid4()}.example.test" + path
    settings.GO_EVENT_API_ORIGIN = base
    calls = []
    headers = {"X-Hookstride-Data-Plane": "go", "X-Hookstride-Managed-Ingress": "1"}

    def edge(request):
        calls.append(request)
        return httpx.Response(404, headers=headers)

    with httpx.Client(transport=httpx.MockTransport(edge)) as client:
        monkeypatch.setattr(control_api, "_ingress_edge", client)
        assert control_api.shopify_ingest_origin(SimpleNamespace(id=uuid4())) == ""
        assert calls == []
        assert control_api.shopify_ingest_origin(project) == base.rstrip("/")
        assert len(calls) == 1
        assert str(calls[0].url) == (
            base.rstrip("/").removesuffix("/go")
            + "/ingest/v2/00000000-0000-0000-0000-000000000000/"
        )
        assert calls[0].method == "POST" and not calls[0].content

        # The event API alone is not evidence of inbound support.
        settings.GO_EVENT_API_ORIGIN = f"https://api-{uuid4()}.example.test/go"
        del headers["X-Hookstride-Managed-Ingress"]
        assert control_api.shopify_ingest_origin(project) == ""


def test_shopify_explicit_origin_has_precedence_over_public_api(settings, monkeypatch):
    project = SimpleNamespace(id=uuid4())
    settings.GO_DASHBOARD_PROJECT_ID = str(project.id)
    settings.GO_EVENT_API_ORIGIN = "https://api.example.test/go"
    monkeypatch.setattr(control_api, "_managed_ingress_reachable", lambda _: pytest.fail(
        "An explicit origin must never fall back to the public event API"
    ))
    settings.GO_INBOUND_ORIGIN = "http://not-https.example.test"
    assert control_api.shopify_ingest_origin(project) == ""
    settings.GO_INBOUND_ORIGIN = "https://dedicated.example.test"
    assert control_api.shopify_ingest_origin(project) == "https://dedicated.example.test"


@pytest.mark.django_db(transaction=True)
def test_only_go_pilot_advertises_public_event_api(staging_project, settings):
    go_project = staging_project()
    django_project = staging_project()
    settings.GO_DASHBOARD_PROJECT_ID = str(go_project.pk)
    settings.GO_EVENT_API_ORIGIN = "https://api-dev.example.test/go"
    origin = ControlProjectSerializer(go_project).data["event_api_origin"]
    assert origin == settings.GO_EVENT_API_ORIGIN
    assert ControlProjectSerializer(django_project).data["event_api_origin"] == ""


@pytest.mark.django_db(transaction=True)
def test_shopify_default_route_conditions_are_project_and_role_scoped(staging_project, settings):
    from apps.ingress.models import EventRoute, IncomingSource

    settings.WEBHOOK_INGRESS_ENABLED = True
    settings.WEBHOOK_GO_ADVANCED_ROUTE_CONDITIONS_ENABLED = True
    settings.WEBHOOK_INGRESS_ENCRYPTION_KEY = base64.urlsafe_b64encode(b"x" * 32).decode()
    project = staging_project()
    ProjectSubscription.objects.create(
        project=project, provider="direct", plan_code="team", status="active",
    )
    settings.GO_DASHBOARD_PROJECT_ID = str(project.id)
    other_project = Project.objects.create(
        account=project.account, name="Other project", slug=str(uuid4()),
    )
    source = IncomingSource.objects.create(
        project=project, provider="shopify", name="Orders", routing="rules",
        signing_secret="test-shopify-app-secret",
    )
    endpoint = Endpoint.objects.create(project=project, name="Receiver", url="https://example.com")
    route = EventRoute.objects.create(
        source=source, endpoint=endpoint, event_pattern="*",
    )
    user = get_user_model().objects.create_user(username="shopify-routing-user")
    membership = AccountMembership.objects.create(
        account=project.account, user=user, role=AccountMembership.Role.VIEWER,
    )
    _, token = ControlToken.issue(
        user=user, name="Dashboard", expires_at=timezone.now() + timedelta(minutes=5),
    )
    control = APIClient()
    control.credentials(HTTP_AUTHORIZATION=f"Bearer {token}")
    path = f"/control/v1/projects/{project.id}/incoming/routes/{route.id}/conditions/"
    conditions = {"mode": "any", "rules": [{"path": "order_number", "op": "exists"}]}
    request = {"conditions": conditions}
    assert control.patch(path, request, format="json").status_code == 403

    membership.role = AccountMembership.Role.DEVELOPER
    membership.save(update_fields=["role"])
    other_path = path.replace(str(project.id), str(other_project.id))
    assert control.patch(other_path, request, format="json").status_code == 404
    route.refresh_from_db()
    assert route.conditions == {}

    response = control.patch(path, request, format="json")
    assert response.status_code == 200, response.json()
    route.refresh_from_db()
    assert route.conditions == conditions
    assert route.condition_signature
    assert route.source_id == source.id and route.endpoint_id == endpoint.id
    assert route.event_pattern == ""
    assert route.condition_pattern == "*"
    assert route.effective_event_pattern == "*"

    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    from apps.controlplane.go_inbound_sync import seal_managed_sources

    key = b"x" * 32
    config = dict(seal_managed_sources(project.pk, key))[source.pk]
    aad = f"hookstride:go-inbound:v1:{project.pk}:{source.pk}".encode("ascii")
    payload = json.loads(AESGCM(key).decrypt(config[:12], config[12:], aad))
    assert payload["routes"] == [
        {"event_pattern": "*", "destination": str(endpoint.pk), "conditions": conditions},
    ]

    # Internal fleet preparation seals paid typed routes before the admission fence.
    settings.GO_DASHBOARD_PROJECT_ID = ""
    assert not seal_managed_sources(project.pk, key)
    config = dict(seal_managed_sources(project.pk, key, fleet=True))[source.pk]
    assert json.loads(AESGCM(key).decrypt(config[:12], config[12:], aad))["routes"] == (
        payload["routes"]
    )
    project.django_admission_epoch = uuid4()
    project.save(update_fields=["django_admission_epoch"])
    config = dict(seal_managed_sources(project.pk, key))[source.pk]
    assert json.loads(AESGCM(key).decrypt(config[:12], config[12:], aad))["routes"] == (
        payload["routes"]
    )



@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("provider", ["shopify", "custom"])
def test_dashboard_managed_source_routes_only_through_go(
    staging_project, monkeypatch, settings, request, provider
):
    import hmac

    settings.WEBHOOK_INGRESS_ENABLED = True
    settings.WEBHOOK_GO_ADVANCED_ROUTE_CONDITIONS_ENABLED = True
    settings.WEBHOOK_INGRESS_ENCRYPTION_KEY = base64.urlsafe_b64encode(bytes(range(32))).decode()
    monkeypatch.setenv(
        "HOOKSTRIDE_GO_INBOUND_CONFIG_KEY", base64.b64encode(b"i" * 32).decode()
    )
    monkeypatch.setenv(
        "HOOKSTRIDE_GO_DELIVERY_CONFIG_KEY", base64.b64encode(b"d" * 32).decode()
    )
    monkeypatch.setenv("HOOKSTRIDE_TEST_PUBLIC_INGRESS", "1")
    project = staging_project()
    project.monthly_event_quota = 5
    project.save(update_fields=["monthly_event_quota"])
    monkeypatch.setenv("HOOKSTRIDE_GO_DELIVERY_PROJECT_ID", str(project.id))
    go, dsn = request.getfixturevalue("go_intake")
    settings.GO_DASHBOARD_PROJECT_ID = str(project.id)
    settings.GO_INBOUND_ORIGIN = ""
    settings.GO_EVENT_API_ORIGIN = "https://go-staging.example.test/go"

    def public_edge(probe_request):
        assert probe_request.url.host == "go-staging.example.test"
        return go.post(probe_request.url.path, content=probe_request.content)

    edge_client = httpx.Client(transport=httpx.MockTransport(public_edge))
    request.addfinalizer(edge_client.close)
    monkeypatch.setattr(control_api, "_ingress_edge", edge_client)

    user = get_user_model().objects.create_user(username="go-inbound-developer")
    AccountMembership.objects.create(account=project.account, user=user, role="developer")
    _, token = ControlToken.issue(
        user=user, name="Dashboard", expires_at=timezone.now() + timedelta(minutes=5)
    )
    _, api_key = APIKey.issue(project=project, name="Fixture")
    endpoint = Endpoint.objects.create(
        project=project, name="Test receiver", url=f"https://{RECEIVER_HOST}/webhooks"
    )
    control = APIClient()
    control.credentials(HTTP_AUTHORIZATION=f"Bearer {token}")
    sources = f"/control/v1/projects/{project.id}/incoming/sources/"
    secret = "sample-shopify-app-secret-not-used-outside-this-test"
    config = {
        "name": "Go test source",
        "provider": provider,
        "routing": "rules",
        "default_destination": str(endpoint.id),
    }
    if provider == "shopify":
        config["signing_secret"] = secret
    # Bootstrap the free receiver before the upgrade. A paid workspace
    # must use the fleet projection instead of the free pilot command.
    call_command("sync_go_project", project=project.id, enable_delivery=True)
    source = control.post(sources, config, format="json")
    assert source.status_code == 201, source.json()
    assert source.json()["ingest_origin"] == settings.GO_EVENT_API_ORIGIN
    assert source.json()["runtime"] == "go"
    if provider == "shopify":
        assert secret not in source.content.decode()
        assert control.post(sources, config, format="json").status_code == 400
    else:
        secret = source.json()["signing_secret"]
    assert secret not in control.get(sources).content.decode()
    assert source.json()["advanced_conditions"] is False
    ProjectSubscription.objects.create(
        project=project, provider="direct", plan_code="team", status="active",
    )
    assert control.get(sources).json()["sources"][0]["advanced_conditions"] is True
    conditions = {"mode": "all", "rules": [
        {"path": "test", "op": "eq", "value": True},
        {"path": "id", "op": "exists"},
    ]}
    if provider == "custom":
        from apps.ingress.models import EventRoute
        EventRoute.objects.filter(source_id=source.json()["id"]).delete()
        route = control.post(
            f"/control/v1/projects/{project.id}/incoming/routes/",
            {
                "source": source.json()["id"], "endpoint": str(endpoint.id),
                "event_pattern": "hookstride.synthetic.*",
                "conditions": conditions,
            }, format="json",
        )
        assert route.status_code == 201, route.json()
    else:
        route_id = source.json()["default_route"]["id"]
        route_url = f"/control/v1/projects/{project.id}/incoming/routes/{route_id}/conditions/"
        assert control.patch(route_url, {}, format="json").status_code == 400
        assert control.patch(
            route_url.replace(route_id, str(uuid4())), {"conditions": conditions}, format="json",
        ).status_code == 404
        settings.WEBHOOK_GO_ADVANCED_ROUTE_CONDITIONS_ENABLED = False
        unavailable = control.patch(route_url, {"conditions": conditions}, format="json")
        assert unavailable.status_code == 403
        assert unavailable.json()["conditions"]
        settings.WEBHOOK_GO_ADVANCED_ROUTE_CONDITIONS_ENABLED = True
        rule = control.patch(route_url, {"conditions": conditions}, format="json")
        assert rule.status_code == 200, rule.json()
        assert rule.json() == {"id": route_id, "conditions": conditions}
    path = "/ingest/v1/" + source.json()["id"] + "/"
    assert control.post(path, {}, format="json").status_code == 404
    path = "/go" + path
    probe = go.post(path, json={})
    assert probe.status_code == 404
    assert probe.headers["X-Hookstride-Managed-Ingress"] == "1"

    from apps.controlplane.go_inbound_sync import (
        seal_managed_source_projection,
        sync_inbound_sources,
    )

    def publish_sources():
        sealed, revisions = seal_managed_source_projection(project.pk, b"i" * 32, fleet=True)
        with psycopg.connect(dsn) as target, target.cursor() as cursor:
            assert sync_inbound_sources(cursor, project.pk, sealed, revisions=revisions)

    publish_sources()
    raw = b'{"id":"fixture","type":"hookstride.synthetic.delivery","test":true}'
    headers = {"Content-Type": "application/json"}
    if provider == "shopify":
        headers["X-Shopify-Hmac-Sha256"] = base64.b64encode(
            hmac.digest(secret.encode(), raw, "sha256")
        ).decode()
    else:
        stamp = str(int(time.time()))
        headers["X-Webhook-Timestamp"] = stamp
        digest = hmac.digest(secret.encode(), stamp.encode() + b"." + raw, "sha256")
        headers["X-Webhook-Signature"] = "sha256=" + digest.hex()
    assert go.post(path, content=b'{"changed":true}', headers=headers).status_code == 401
    first = go.post(path, content=raw, headers=headers)
    assert first.status_code == 200, first.text
    event_type = "shopify.event" if provider == "shopify" else "hookstride.synthetic.delivery"
    assert first.json()["routed"] == 1 and first.json()["event_type"] == event_type
    again = go.post(path, content=raw, headers={**headers, "X-Shopify-Topic": "other/topic"})
    assert again.json()["duplicate"] and again.json()["id"] == first.json()["id"]
    history = go.get("/api/v1/events/", headers={"Authorization": f"Bearer {api_key}"}).json()
    assert len(history["results"]) == 1 and history["results"][0]["endpoint"] == str(endpoint.id)
    with psycopg.connect(dsn) as target:
        [ciphertext] = target.execute(
            "SELECT config FROM hookstride_data.inbound_source_configs WHERE id=%s",
            (source.json()["id"],),
        ).fetchone()
        assert secret.encode() not in ciphertext

    if provider == "shopify":
        unmatched = b'{"id":"fixture-other","test":false}'
        unmatched_headers = {
            **headers,
            "X-Shopify-Topic": "test/true",
            "X-Shopify-Hmac-Sha256": base64.b64encode(
                hmac.digest(secret.encode(), unmatched, "sha256")
            ).decode(),
        }
        rejection = go.post(path, content=unmatched, headers=unmatched_headers)
        assert rejection.status_code == 200, rejection.text
        assert rejection.json()["routed"] == 0
        Endpoint.objects.filter(pk=endpoint.pk).update(is_active=False)
        publish_sources()
        assert go.post(path, content=raw, headers=headers).status_code == 404


@pytest.mark.django_db(transaction=True)
def test_dashboard_reads_go_history_without_sharing_credentials(
    staging_project, monkeypatch, settings, tmp_path, request
):
    go, dsn = request.getfixturevalue("go_intake")
    project = staging_project()
    endpoint = Endpoint.objects.create(
        project=project,
        name="Booking receiver",
        url=f"https://{RECEIVER_HOST}/hookstride?token=private-url",
    )
    _, api_key = APIKey.issue(project=project, name="Fixture")
    read_token = "whdr_" + "2a" * 32
    monkeypatch.setenv("HOOKSTRIDE_GO_DASHBOARD_READ_TOKEN", read_token)
    monkeypatch.setenv(
        "HOOKSTRIDE_GO_DELIVERY_CONFIG_KEY", base64.b64encode(bytes(range(32))).decode()
    )
    call_command("sync_go_project", project=project.id, enable_delivery=True)
    settings.GO_DASHBOARD_PROJECT_ID = str(project.id).upper()
    settings.GO_DASHBOARD_ORIGIN = str(go.base_url)
    settings.GO_DASHBOARD_READ_TOKEN = read_token

    probe_id = uuid4().hex
    payload = {"token": "private-payload", "room": 42, "probe_id": probe_id}
    api_auth = {"Authorization": f"Bearer {api_key}"}
    accepted = go.post(
        "/api/v2/events/",
        headers={**api_auth, "Idempotency-Key": "synthetic-" + probe_id},
        json={
            "endpoint": str(endpoint.id),
            "event_type": PROBE_EVENT,
            "payload": payload,
        },
    )
    assert accepted.status_code == 201
    assert accepted.headers["X-Hookstride-Data-Plane"] == "go"
    assert accepted.headers["Cache-Control"] == "no-store"
    event_id = accepted.json()["id"]
    lookup = f"/api/v1/events/{event_id}/"
    service_auth = {
        "Authorization": f"Bearer {read_token}",
        "X-Hookstride-Project": str(project.id),
    }
    assert go.get(lookup, headers=service_auth).status_code == 200
    assert go.get(lookup.replace("/v1/", "/v2/"), headers=service_auth).status_code == 401
    assert go.get(lookup.replace("/v1/", "/v2/"), headers=api_auth).status_code == 200
    health = go.get("/api/v2/health/")
    assert health.json() == {"status": "ok", "runtime": "go", "api_version": "v2"}
    with signed_receiver_proxy(tmp_path, endpoint.signing_secret) as (proxy, cert, receipts):
        with subprocess.Popen(
            [os.environ["HOOKSTRIDE_DATA_PLANE_TEST_BINARY"], "deliver-project"],
            env={
                **os.environ,
                "HOOKSTRIDE_DATA_PLANE_DATABASE_URL": dsn,
                "HOOKSTRIDE_GO_DELIVERY_PROJECT_ID": str(project.id),
                "HOOKSTRIDE_GO_DELIVERY_EGRESS_PROXY": proxy,
                "SSL_CERT_FILE": str(cert),
            },
        ) as worker:
            try:
                deadline = time.monotonic() + 8
                while time.monotonic() < deadline and worker.poll() is None:
                    event = go.get(f"/api/v1/events/{event_id}/", headers=api_auth).json()
                    if event["status"] == "delivered":
                        break
                    time.sleep(0.05)
                else:
                    pytest.fail("The Go worker did not persist a signed delivery.")
            finally:
                worker.terminate()
        with sqlite3.connect(receipts) as receiver:
            assert receiver.execute("SELECT probe_id, event_id FROM receipts").fetchall() == [
                (probe_id, event_id)
            ]

    users = get_user_model()
    member = users.objects.create_user(username="member")
    outsider = users.objects.create_user(username="outsider")
    AccountMembership.objects.create(
        account=project.account, user=member, role=AccountMembership.Role.DEVELOPER
    )
    control = APIClient()

    def authenticate(user):
        _, token = ControlToken.issue(
            user=user, name="Dashboard", expires_at=timezone.now() + timedelta(minutes=5)
        )
        control.credentials(HTTP_AUTHORIZATION=f"Bearer {token}")

    root = f"/control/v1/projects/{project.id}/"
    authenticate(outsider)
    assert control.get(root + "events/").status_code == 404
    assert control.get(root + "events/export/").status_code == 404
    assert control.get(root + "events/" + event_id + "/").status_code == 404
    authenticate(member)
    listing = control.get(root + "events/", {"q": "Booking receiver"})
    assert listing.status_code == 200
    assert listing.json()["count"] == 1
    assert listing.json()["results"][0]["destination_name"] == "Booking receiver"
    assert control.get(root + "events/", {"origin": "incoming"}).json()["count"] == 0
    assert control.get(root + "events/", {"page": 2}).status_code == 404
    detail = control.get(root + "events/" + event_id + "/")
    assert detail.status_code == 200
    assert detail.json()["id"] == event_id
    assert detail.json()["status"] == "delivered"
    assert detail.json()["payload"] == {**payload, "token": "[REDACTED]"}
    assert "private-url" not in detail.content.decode()
    assert detail.json()["attempts"][0]["status_code"] == 200
    assert detail.json()["attempts"][0]["receiver_response_ms"] is not None
    assert control.get(root + "delivery-stats/").json()["events"]["delivered"] == 1
    assert (
        control.get(root + "delivery-metrics/").json()["attempts"]["mean_receiver_response_ms"]
        == pytest.approx(detail.json()["attempts"][0]["receiver_response_ms"], abs=1)
    )
    csv_export = control.get(root + "events/export/", {"q": "Booking receiver"})
    assert csv_export.status_code == 200
    assert csv_export["Content-Disposition"] == "attachment; filename=hookstride-activity.csv"
    assert csv_export["X-Hookstride-Export-Truncated"] == "false"
    assert event_id in csv_export.content.decode()
    assert "Booking receiver" in csv_export.content.decode()
    assert "private-url" not in csv_export.content.decode()
    json_export = control.get(root + "events/export/", {"export_type": "json"})
    assert json_export.status_code == 200
    assert json_export["Cache-Control"] == "private, no-store"
    assert json_export.json() == {"results": [detail.json()], "truncated": False, "limit": 200}
    assert control.get(root + "events/export/", {"origin": "incoming"}).status_code == 404
    replay_url = root + "events/" + event_id + "/replay/"
    assert control.post(replay_url).status_code == 400
    blocked = control.post(replay_url, {"request_id": str(uuid4())}, format="json")
    # History access alone cannot grant replay authority on a pilot project.
    assert project.django_admission_epoch is None
    assert blocked.status_code == 404, blocked.json()

    api_headers = {"Authorization": f"Bearer {read_token}", "X-Hookstride-Project": str(project.id)}
    assert go.post("/api/v1/events/", headers=api_headers).status_code == 401
    assert go.post("/api/v1/events/fanout/", headers=api_headers).status_code == 401
    assert go.post(f"/api/v1/events/{event_id}/replay/", headers=api_headers).status_code == 401
    api_headers["X-Hookstride-Project"] = str(uuid4())
    assert go.get("/api/v1/events/", headers=api_headers).status_code == 401
    assert go.get("/api/v1/events/export/?export_type=json", headers=api_headers).status_code == 401

    rotated = "whdr_" + "3b" * 32
    monkeypatch.setenv("HOOKSTRIDE_GO_DASHBOARD_READ_TOKEN", rotated)
    call_command("sync_go_project", project=project.id)
    assert control.get(root + "events/").status_code == 503
    assert control.get(root + "events/" + event_id + "/").status_code == 503
    settings.GO_DASHBOARD_READ_TOKEN = rotated
    assert control.get(root + "events/").json()["count"] == 1


@pytest.mark.django_db(transaction=True)
def test_dashboard_destination_test_uses_go_and_deduplicates_retries(
    staging_project, go_intake, monkeypatch, settings
):
    go, _ = go_intake
    project = staging_project()
    endpoint = Endpoint.objects.create(
        project=project, name="Staging receiver", url=f"https://{RECEIVER_HOST}/hookstride"
    )
    foreign = staging_project()
    other_endpoint = Endpoint.objects.create(
        project=foreign, name="Other receiver", url=f"https://{RECEIVER_HOST}/other"
    )
    _, api_key = APIKey.issue(project=project, name="Fixture")
    _, other_key = APIKey.issue(project=foreign, name="Foreign fixture")
    monkeypatch.setenv(
        "HOOKSTRIDE_GO_DELIVERY_CONFIG_KEY", base64.b64encode(bytes(range(32))).decode()
    )
    call_command("sync_go_project", project=project.id, enable_delivery=True)
    settings.GO_DASHBOARD_PROJECT_ID = str(project.id)
    settings.GO_DASHBOARD_ORIGIN = str(go.base_url)
    member = get_user_model().objects.create_user(username="test-member")
    membership = AccountMembership.objects.create(
        account=project.account, user=member, role=AccountMembership.Role.VIEWER
    )
    _, token = ControlToken.issue(
        user=member, name="Dashboard", expires_at=timezone.now() + timedelta(minutes=5)
    )
    control = APIClient()
    control.credentials(HTTP_AUTHORIZATION=f"Bearer {token}")
    root = f"/control/v1/projects/{project.id}/destinations/"
    test_url = root + f"{endpoint.id}/go-test/"
    data = {"request_id": str(uuid4())}

    def send(url, key):
        return control.post(url, data, format="json", HTTP_X_HOOKSTRIDE_DELIVERY_KEY=key)

    assert send(test_url, api_key).status_code == 403
    membership.role = AccountMembership.Role.DEVELOPER
    membership.save(update_fields=["role"])
    assert send(root + f"{other_endpoint.id}/go-test/", api_key).status_code == 404
    assert send(test_url, other_key).status_code == 400
    accepted = send(test_url, api_key)
    assert accepted.status_code == 202
    event_id = accepted.json()["id"]
    assert send(test_url, api_key).json() == {"id": event_id}
    assert not UsageMonthly.objects.filter(project=project).exists()
    event = go.get(f"/api/v1/events/{event_id}/", headers={"Authorization": f"Bearer {api_key}"})
    assert event.status_code == 200
    assert event.json()["event_type"] == "webhook.test"
    assert event.json()["payload"] == {"source": "destination_setup"}


@pytest.mark.django_db(transaction=True)
def test_dashboard_history_during_concurrent_go_writes(
    staging_project, monkeypatch, settings, request,
):
    """Exercise the real Go process and independent Django dashboard session."""
    from concurrent.futures import ThreadPoolExecutor

    monkeypatch.setenv("HOOKSTRIDE_GO_SHARED_ADMISSION", "1")
    monkeypatch.setenv("HOOKSTRIDE_GO_AUTH_POOL_MAX_CONNS", "2")
    monkeypatch.setenv("HOOKSTRIDE_GO_BOUNDED_AUTH_WAIT", "1")
    go, dsn = request.getfixturevalue("go_intake")
    project = staging_project()
    project.monthly_event_quota = 400
    project.save(update_fields=["monthly_event_quota"])
    endpoint = Endpoint.objects.create(
        project=project, name="Load fixture", url="https://example.com/fixture",
    )
    _, key = APIKey.issue(project=project, name="Writer")
    read_token = "whdr_" + "3c" * 32
    monkeypatch.setenv("HOOKSTRIDE_GO_DASHBOARD_READ_TOKEN", read_token)
    call_command("sync_go_project", project=project.id)
    settings.GO_DASHBOARD_PROJECT_ID = str(project.id)
    settings.GO_DASHBOARD_ORIGIN = str(go.base_url)
    settings.GO_DASHBOARD_READ_TOKEN = read_token
    member = get_user_model().objects.create_user(username="load-dashboard")
    AccountMembership.objects.create(
        account=project.account, user=member, role=AccountMembership.Role.DEVELOPER,
    )
    _, token = ControlToken.issue(
        user=member, name="Dashboard", expires_at=timezone.now() + timedelta(minutes=5),
    )
    control = APIClient()
    control.credentials(HTTP_AUTHORIZATION=f"Bearer {token}")
    root = f"/control/v1/projects/{project.pk}/"
    start = threading.Barrier(5)

    def write(stream):
        start.wait(timeout=5)
        ids = []
        for index in range(100):
            response = go.post(
                "/api/v1/events/",
                headers={"Authorization": f"Bearer {key}", "Idempotency-Key": f"{stream}-{index}"},
                json={"endpoint": str(endpoint.id), "event_type": "load.test", "payload": {}},
            )
            assert response.status_code == 201
            ids.append(response.json()["id"])
        return ids

    with ThreadPoolExecutor(max_workers=4) as workers:
        pending = [workers.submit(write, stream) for stream in range(4)]
        start.wait(timeout=5)
        samples = []
        while not all(task.done() for task in pending):
            for path in ("events/", "delivery-stats/", "delivery-metrics/"):
                response = control.get(root + path)
                assert response.status_code == 200
                if path == "events/":
                    samples.append(response.json()["count"])
        ids = [item for task in pending for item in task.result()]
    assert any(0 < count < 400 for count in samples)
    assert len(set(ids)) == 400
    assert control.get(root + "events/").json()["count"] == 400
    assert control.get(root + "delivery-stats/").json()["events"]["total"] == 400
    with psycopg.connect(dsn) as db:
        assert db.execute(
            """SELECT sum(accepted) FROM hookstride_data.monthly_usage WHERE project_id=%s""",
            (project.pk,),
        ).fetchone() == (400,)


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("plan", ["free", "flex", "team"])
def test_fleet_shopify_setup_ignores_obsolete_pilot_restrictions(staging_project, settings, plan):
    from apps.controlplane.go_inbound_sync import seal_managed_sources
    from apps.ingress.models import EventRoute, IncomingSource

    settings.WEBHOOK_INGRESS_ENABLED = True
    settings.WEBHOOK_INGRESS_ENCRYPTION_KEY = base64.urlsafe_b64encode(bytes(range(32))).decode()
    settings.GO_DASHBOARD_PROJECT_ID = ""
    settings.GO_INBOUND_ORIGIN = "https://ingress.example.test"
    project = staging_project()
    ProjectSubscription.objects.create(
        project=project, provider="direct", plan_code=plan,
        metadata={"flex_credits": 25000} if plan == "flex" else {},
    )
    Project.objects.create(account=project.account, name="Sibling", slug=str(uuid4()))
    UsageMonthly.objects.create(
        project=project, period_start=timezone.localdate().replace(day=1), events_ingested=1,
    )
    project.django_admission_epoch = uuid4()
    project.save(update_fields=["django_admission_epoch"])
    user = get_user_model().objects.create_user(username="fleet-shopify-" + plan)
    AccountMembership.objects.create(account=project.account, user=user, role="developer")
    _, token = ControlToken.issue(
        user=user, name="Dashboard", expires_at=timezone.now() + timedelta(minutes=5),
    )
    endpoint = Endpoint.objects.create(project=project, name="Receiver", url="https://example.com/webhook")
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {token}")
    path = f"/control/v2/projects/{project.pk}/incoming/sources/"
    assert control_api.shopify_setup_available(project)
    listed = client.get(path)
    assert listed.status_code == 200, listed.content
    assert listed.json()["shopify_ingest_origin"] == settings.GO_INBOUND_ORIGIN
    secret = "fixture-fleet-shopify-secret"
    response = client.post(path, {
        "name": "Shopify orders", "provider": "shopify", "routing": "rules",
        "default_destination": str(endpoint.pk), "signing_secret": secret,
    }, format="json")
    assert response.status_code == 201, response.content
    assert secret not in response.content.decode()
    source = IncomingSource.objects.get(pk=response.json()["id"])
    assert EventRoute.objects.filter(source=source, endpoint=endpoint, event_pattern="*").exists()
    assert source.pk in dict(seal_managed_sources(project.pk, b"i" * 32, fleet=True))
    replacement = "fixture-replacement-shopify-secret"
    rotated = client.post(
        path + str(source.pk) + "/secret/", {"signing_secret": replacement}, format="json",
    )
    assert rotated.status_code == 200, rotated.content
    source.refresh_from_db()
    assert source.get_signing_secret() == replacement
    assert replacement not in client.get(path).content.decode()

    # No permission to set up Shopify merely by holding a legacy pilot ID
    # when the pilot's actual single-project/free-quota prerequisites fail.
    legacy = staging_project()
    AccountMembership.objects.create(account=legacy.account, user=user, role="developer")
    legacy_endpoint = Endpoint.objects.create(
        project=legacy, name="Legacy receiver", url="https://example.com/webhook",
    )
    UsageMonthly.objects.create(
        project=legacy, period_start=timezone.localdate().replace(day=1), events_ingested=1,
    )
    settings.GO_DASHBOARD_PROJECT_ID = str(legacy.pk)
    legacy_path = f"/control/v2/projects/{legacy.pk}/incoming/sources/"
    assert not control_api.shopify_setup_available(legacy)
    assert client.get(legacy_path).json()["shopify_ingest_origin"] == ""
    assert client.post(legacy_path, {
        "name": "Blocked", "provider": "shopify", "routing": "rules",
        "default_destination": str(legacy_endpoint.pk),
        "signing_secret": "fixture-another-shopify-secret",
    }, format="json").status_code == 400
    testing = SimpleNamespace(
        environment=Project.Environment.TESTING, django_admission_epoch=uuid4(),
    )
    assert not control_api.shopify_setup_available(testing)


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("provider", ["checkout", "sumsub", "standard_webhooks"])
def test_native_source_setup_requires_project_authority_and_capable_edge(
    staging_project, settings, monkeypatch, provider,
):
    from contextlib import nullcontext

    from django.core.cache import cache

    from apps.controlplane.go_inbound_sync import seal_managed_sources
    from apps.ingress.models import EventRoute, IncomingSource

    settings.WEBHOOK_INGRESS_ENABLED = True
    settings.WEBHOOK_INGRESS_ENCRYPTION_KEY = base64.urlsafe_b64encode(bytes(range(32))).decode()
    settings.GO_DASHBOARD_PROJECT_ID = ""
    settings.GO_INBOUND_ORIGIN = f"https://{uuid4()}.example.test"
    project, other = staging_project(), staging_project()
    owner = get_user_model().objects.create_user(username="native-owner")
    viewer = get_user_model().objects.create_user(username="native-viewer")
    AccountMembership.objects.create(account=project.account, user=owner, role="developer")
    AccountMembership.objects.create(account=project.account, user=viewer, role="viewer")

    def client_for(user):
        _, token = ControlToken.issue(
            user=user, name="Dashboard", expires_at=timezone.now() + timedelta(minutes=5),
        )
        client = APIClient()
        client.credentials(HTTP_AUTHORIZATION=f"Bearer {token}")
        return client

    client = client_for(owner)
    endpoint = Endpoint.objects.create(project=project, name="Receiver", url="https://example.com")
    outside = Endpoint.objects.create(project=other, name="Other", url="https://example.com")
    path = f"/control/v2/projects/{project.pk}/incoming/sources/"
    secret = ("whsec_" + base64.b64encode(bytes(range(32))).decode()
              if provider == "standard_webhooks" else "fixture-provider-signing-secret")
    payload = {
        "name": "Provider events", "provider": provider, "routing": "rules",
        "default_destination": str(endpoint.pk), "signing_secret": secret,
    }
    headers = {
        "X-Hookstride-Data-Plane": "go",
        "X-Hookstride-Managed-Ingress": "1",
    }

    def edge(method, url):
        assert method == "POST"
        assert url == (
            settings.GO_INBOUND_ORIGIN + "/ingest/v2/00000000-0000-0000-0000-000000000000/"
        )
        return nullcontext(httpx.Response(404, headers=headers))

    monkeypatch.setattr(control_api._ingress_edge, "stream", edge)
    assert client.post(path, payload, format="json").status_code == 400
    project.django_admission_epoch = uuid4()
    project.save(update_fields=["django_admission_epoch"])
    assert client.post(path, payload, format="json").status_code == 400
    cache.delete(control_api._ingress_probe_cache_key(
        "go-native-setup", settings.GO_INBOUND_ORIGIN,
    ))
    headers["X-Hookstride-Native-Setup"] = "checkout,sumsub,standard_webhooks,unknown"
    assert client.get(path).json()["native_setup_providers"] == [
        "checkout", "standard_webhooks", "sumsub",
    ]
    assert client_for(viewer).post(path, payload, format="json").status_code == 403
    for changes, expected in [
        ({"provider": "cloudinary"}, 400),
        ({"signing_secret": "weak"}, 400),
        ({"default_destination": str(outside.pk)}, 404),
        ({"default_destination": None}, 400),
    ]:
        assert client.post(path, {**payload, **changes}, format="json").status_code == expected
    testing = SimpleNamespace(
        environment=Project.Environment.TESTING,
        django_admission_epoch=project.django_admission_epoch,
    )
    assert control_api._native_setup(testing, settings.GO_INBOUND_ORIGIN) == ("", ())
    assert not IncomingSource.objects.filter(project=project).exists()

    result = client.post(path, payload, format="json")
    assert result.status_code == 201, result.content
    assert secret.encode() not in result.content
    source = IncomingSource.objects.get(pk=result.json()["id"])
    assert source.go_managed and source.uses_go
    route = EventRoute.objects.get(source=source, endpoint=endpoint, event_pattern="*")
    assert not seal_managed_sources(project.pk, b"k" * 32)
    assert source.pk in dict(seal_managed_sources(project.pk, b"k" * 32, fleet=True))
    replacement = ("whsec_" + base64.b64encode(bytes(reversed(range(32)))).decode()
                   if provider == "standard_webhooks" else "fixture-replacement-provider-secret")
    rotation = client.post(
        path + str(source.pk) + "/secret/", {"signing_secret": replacement}, format="json",
    )
    assert rotation.status_code == 200, rotation.content
    source.refresh_from_db()
    assert source.get_signing_secret() == replacement
    assert replacement.encode() not in client.get(path).content
    route.is_active = False
    route.save(update_fields=["is_active"])
    assert not seal_managed_sources(project.pk, b"k" * 32, fleet=True)

def test_native_source_rollout_does_not_expand_legacy_create_serializer():
    from apps.ingress.serializers import IncomingSourceCreateSerializer

    legacy = IncomingSourceCreateSerializer().fields["provider"].choices
    managed = control_api.SourceInput().fields["provider"].choices
    assert set(managed) == set(legacy) | set(control_api.NATIVE_SETUP_PROVIDERS)
    assert "braintree" not in managed
    assert "gitbucket" not in legacy and "medusa_cloud" not in legacy


@pytest.mark.django_db(transaction=True)
def test_standard_destination_configuration_is_project_bound_and_versioned(staging_project):
    project = staging_project()
    endpoint = Endpoint.objects.create(
        project=project, name="Standard Webhook", url="https://example.com/webhook",
        signing_protocol=Endpoint.SigningProtocol.STANDARD_WEBHOOKS,
    )
    key = bytes(range(32))
    destination_data = Endpoint.objects.filter(pk=endpoint.pk).values_list(
        "id", "url", "signing_secret_ciphertext", "signing_protocol",
        "standard_signing_secret_ciphertext",
    )
    configs, _ = seal_destinations(project.pk, destination_data, key)
    blob = dict(configs)[endpoint.pk]
    assert endpoint.signing_secret_ciphertext == ""
    assert endpoint.signing_secret_legacy == ""
    assert endpoint.standard_signing_secret_ciphertext != ""
    # Simulate an old control-plane binary trying to rotate a legacy field:
    # the database must reject this downgrade, even without model validation.
    from django.db import IntegrityError, transaction
    with pytest.raises(IntegrityError), transaction.atomic():
        endpoint.signing_secret_ciphertext = endpoint.standard_signing_secret_ciphertext
        endpoint.save(update_fields=["signing_secret_ciphertext"])
    aad = f"hookstride:go-destination:v3:{project.pk}:{endpoint.pk}".encode()
    cfg = json.loads(AESGCM(key).decrypt(blob[:12], blob[12:], aad))
    assert cfg == {
        "url": endpoint.url, "secret": endpoint.signing_secret,
        "signing_protocol": "standard_webhooks",
    }
    for version in ("v1", "v2"):
        with pytest.raises(InvalidTag):
            AESGCM(key).decrypt(
                blob[:12], blob[12:],
                f"hookstride:go-destination:{version}:{project.pk}:{endpoint.pk}".encode(),
            )
    with pytest.raises(InvalidTag):
        AESGCM(key).decrypt(
            blob[:12], blob[12:], aad.replace(str(project.pk).encode(), str(uuid4()).encode()),
        )


@pytest.mark.django_db(transaction=True)
def test_scoped_event_key_control_to_go_projection(
    staging_project, go_intake, settings, monkeypatch,
):
    """Actual Django issue/rotate/revoke and target PG/Go HTTP (fully disposable)."""
    from apps.api_keys.capabilities import (
        scoped_event_keys_available,
        scoped_go_digest,
        scoped_project_keys_available,
        scoped_resource_keys_available,
    )
    from apps.controlplane.go_history_key import fleet_history_token
    from apps.controlplane.go_project_sync import (
        mark_scoped_event_key_projection,
        sync_api_keys,
    )

    client, dsn = go_intake
    project = staging_project()
    project.django_admission_epoch = uuid4()
    project.save(update_fields=["django_admission_epoch"])
    endpoint = Endpoint.objects.create(
        project=project, name="Scoped fixture", url="https://example.com",
    )
    settings.GO_SCOPED_EVENT_KEYS_ENABLED = True
    settings.GO_INBOUND_ORIGIN = "https://api-dev.hookstride.com"
    settings.GO_DASHBOARD_ORIGIN = str(client.base_url).rstrip("/")
    settings.GO_DASHBOARD_READ_TOKEN = "whdr_" + "a" * 64
    token = fleet_history_token(settings.GO_DASHBOARD_READ_TOKEN, project.pk)
    dashboard_digest = history_key_digest(token, project.pk)

    # Only the public edge network call is redirected to this real loopback
    # Go fixture. Private scoped capability and projection are exercised live.
    def local_public_edge(*, project_scopes=False, resource_scopes=False):
        response = client.get("/api/v2/health/")
        return (
            response.status_code == 200
            and response.headers.get("X-Hookstride-Scoped-Event-Keys") == "whrks-v1"
            and (not project_scopes or response.headers.get(
                "X-Hookstride-Scoped-Project-Keys"
            ) == "whrks-v2")
            and (not resource_scopes or response.headers.get(
                "X-Hookstride-Scoped-Resource-Keys"
            ) == "whrks-v3")
        )

    monkeypatch.setattr(
        "apps.api_keys.capabilities.public_scoped_event_edge_available", local_public_edge,
    )

    monkeypatch.setattr("apps.api_keys.capabilities.public_resource_edge_available", lambda: True)

    with psycopg.connect(dsn) as target:
        target.execute(
            """INSERT INTO hookstride_data.projects (
               id, active, monthly_limit, config_generation, config_expires_at
            ) VALUES (%s,true,10,1,now()+interval '5 minutes')""",
            (project.pk,),
        )
        target.execute(
            "INSERT INTO hookstride_data.destinations(project_id,id) VALUES(%s,%s)",
            (project.pk, endpoint.pk),
        )
        target.execute(
            "INSERT INTO hookstride_data.dashboard_read_keys(project_id,digest) VALUES(%s,%s)",
            (project.pk, dashboard_digest),
        )
        target.execute(
            """INSERT INTO hookstride_data.managed_inbound_authority(project_id,expires_at)
               VALUES(%s,now()+interval '1 hour')""",
            (project.pk,),
        )
        # Scope receipt is normally written only after the real fleet handoff.
        # The isolated target fixture intentionally installs just the exact
        # owner-authority column in a transactional synthetic setup to exercise
        # the same publisher statement without a real workspace transfer.
        column_existed = target.execute(
            """SELECT EXISTS(SELECT FROM pg_attribute
                WHERE attrelid='hookstride_data.projects'::regclass
                  AND attname='delivery_authority_handoff_epoch' AND NOT attisdropped)"""
        ).fetchone()[0]
        assert not column_existed, "test requires the ordinary disposable schema"
        target.execute(
            "ALTER TABLE hookstride_data.projects ADD COLUMN delivery_authority_handoff_epoch uuid",
        )
        target.execute(
            "UPDATE hookstride_data.projects SET delivery_authority_handoff_epoch=%s WHERE id=%s",
            (project.django_admission_epoch, project.pk),
        )
    try:
        assert not scoped_event_keys_available(project)
        with psycopg.connect(dsn) as target, target.cursor() as cursor:
            mark_scoped_event_key_projection(cursor, project.pk)
        assert scoped_event_keys_available(project)
        key, raw = APIKey.issue(
            project=project, name="Scoped", scopes=["events:write", "events:read"],
            expires_at=timezone.now() + timedelta(days=30),
        )

        def project_keys():
            config = read_locked_configuration(project.pk, None, None, fleet=True)
            assert config.disabled_reason is None
            with psycopg.connect(dsn) as target, target.cursor() as cursor:
                sync_api_keys(cursor, project.pk, config.keys, key_scopes=config.key_scopes)

        project_keys()
        with psycopg.connect(dsn) as target:
            projected = target.execute(
                """SELECT scopes, expires_at > now(), expires_at <= now()+interval '2 minutes'
                   FROM hookstride_data.api_keys WHERE digest=%s AND project_id=%s""",
                (scoped_go_digest(bytes.fromhex(key.key_hash)), project.pk),
            ).fetchone()
        assert projected is not None
        grants = [value.decode("ascii") if isinstance(value, bytes) else value
                  for value in projected[0]]
        assert grants == ["events:read", "events:write"] and projected[1:] == (True, True)
        body = {"endpoint": str(endpoint.pk), "event_type": "scoped.fixture", "payload": {}}
        headers = {"Authorization": f"Bearer {raw}", "Idempotency-Key": "scoped-first"}
        accepted = client.post("/api/v2/events/", headers=headers, json=body)
        assert accepted.status_code == 201, accepted.text
        duplicate = client.post("/api/v2/events/", headers=headers, json=body)
        assert duplicate.status_code == 200 and duplicate.json()["id"] == accepted.json()["id"]
        path = f"/api/v2/events/{accepted.json()['id']}/"
        assert client.get(path, headers=headers).status_code == 200
        assert client.post(path + "replay/", headers=headers).status_code == 401
        assert client.get("/api/v2/stats/", headers=headers).status_code == 401

        # Re-publish through the Django projection before each expiry.
        # The Go authorizer must still return the original receipt.
        previous = None
        for _ in range(3):
            project_keys()
            with psycopg.connect(dsn) as target:
                deadline, fresh = target.execute(
                    """SELECT expires_at, expires_at > now()
                              AND expires_at <= now()+interval '2 minutes'
                       FROM hookstride_data.api_keys WHERE digest=%s AND project_id=%s""",
                    (scoped_go_digest(bytes.fromhex(key.key_hash)), project.pk),
                ).fetchone()
            assert fresh and (previous is None or deadline > previous)
            previous = deadline
            retry = client.post("/api/v2/events/", headers=headers, json=body)
            assert retry.status_code == 200 and retry.json()["id"] == accepted.json()["id"]

        # Model the observed short target lease near a renewal deadline, while
        # the authoritative source credential remains active for thirty days.
        # Real PostgreSQL and the real Go HTTP authorizer must refuse the
        # elapsed projection and resume only after actual source reprojection.
        with psycopg.connect(dsn) as target:
            target.execute(
                """UPDATE hookstride_data.api_keys
                   SET expires_at=clock_timestamp()+interval '1 second'
                   WHERE digest=%s AND project_id=%s""",
                (scoped_go_digest(bytes.fromhex(key.key_hash)), project.pk),
            )
        time.sleep(1.2)
        key.refresh_from_db()
        assert key.is_active and key.expires_at > timezone.now()
        assert client.post("/api/v2/events/", headers=headers, json=body).status_code == 401
        assert client.get(path, headers=headers).status_code == 404
        project_keys()
        renewed = client.post("/api/v2/events/", headers=headers, json=body)
        assert renewed.status_code == 200 and renewed.json()["id"] == accepted.json()["id"]
        assert client.get(path, headers=headers).status_code == 200
        with psycopg.connect(dsn) as target:
            assert target.execute(
                """SELECT expires_at > now(), expires_at <= now()+interval '2 minutes'
                   FROM hookstride_data.api_keys WHERE digest=%s AND project_id=%s""",
                (scoped_go_digest(bytes.fromhex(key.key_hash)), project.pk),
            ).fetchone() == (True, True)
            # A valid scoped key must still refuse an actual foreign target.
            foreign_project, foreign_endpoint = uuid4(), uuid4()
            target.execute(
                """INSERT INTO hookstride_data.projects(id,active,monthly_limit)
                   VALUES(%s,true,10)""", (foreign_project,),
            )
            target.execute(
                "INSERT INTO hookstride_data.destinations(project_id,id) VALUES(%s,%s)",
                (foreign_project, foreign_endpoint),
            )
        try:
            denied = client.post(
                "/api/v2/events/",
                headers={"Authorization": f"Bearer {raw}", "Idempotency-Key": "foreign-renewal"},
                json={**body, "endpoint": str(foreign_endpoint)},
            )
            assert denied.status_code == 400
            with psycopg.connect(dsn) as target:
                assert target.execute(
                    "SELECT count(*) FROM hookstride_data.events WHERE project_id IN (%s,%s)",
                    (project.pk, foreign_project),
                ).fetchone()[0] == 1
        finally:
            with psycopg.connect(dsn) as target:
                target.execute(
                    "DELETE FROM hookstride_data.destinations WHERE project_id=%s",
                    (foreign_project,),
                )
                target.execute(
                    "DELETE FROM hookstride_data.projects WHERE id=%s", (foreign_project,),
                )

        # Reprojection must never extend the authoritative source deadline.
        # Exercise actual elapsed source expiry, not a mocked authorization.
        short, short_raw = APIKey.issue(
            project=project, name="Short source lease", scopes=key.scopes,
            expires_at=timezone.now() + timedelta(seconds=5),
        )
        project_keys()
        with psycopg.connect(dsn) as target:
            projected_expiry = target.execute(
                """SELECT expires_at FROM hookstride_data.api_keys
                   WHERE digest=%s AND project_id=%s""",
                (scoped_go_digest(bytes.fromhex(short.key_hash)), project.pk),
            ).fetchone()[0]
        assert projected_expiry == short.expires_at
        time.sleep(max(0, (short.expires_at - timezone.now()).total_seconds()) + 0.2)
        assert not short.is_usable()
        project_keys()
        short_headers = {"Authorization": f"Bearer {short_raw}"}
        assert client.post("/api/v2/events/", headers=short_headers, json=body).status_code == 401
        assert client.get(path, headers=short_headers).status_code == 404
        short.revoke()

        new, replacement = APIKey.issue(
            project=project, name=key.name, scopes=key.scopes, replacing=key,
            expires_at=key.expires_at,
        )
        assert new.scopes == key.scopes
        project_keys()
        assert client.get(path, headers=headers).status_code == 404
        new_headers = {"Authorization": f"Bearer {replacement}"}
        assert client.get(path, headers=new_headers).status_code == 200
        new.revoke()
        project_keys()
        assert client.get(path, headers=new_headers).status_code == 404
        assert client.post("/api/v2/events/", headers=new_headers, json=body).status_code == 401
        with psycopg.connect(dsn) as target:
            assert target.execute(
                "SELECT count(*) FROM hookstride_data.events WHERE project_id=%s",
                (project.pk,),
            ).fetchone()[0] == 1

        assert scoped_project_keys_available(project)
        replay, replay_raw = APIKey.issue(
            project=project, name="Replay", scopes=["events:replay"],
            expires_at=timezone.now() + timedelta(days=30),
        )
        metrics, metrics_raw = APIKey.issue(
            project=project, name="Metrics", scopes=["metrics:read"],
            expires_at=timezone.now() + timedelta(days=30),
        )
        project_keys()
        replay_headers = {"Authorization": f"Bearer {replay_raw}", "Idempotency-Key": "replay-once"}
        metrics_headers = {"Authorization": f"Bearer {metrics_raw}"}
        assert client.get("/api/v2/stats/", headers=metrics_headers).status_code == 200
        assert client.get(path, headers=metrics_headers).status_code == 404
        assert client.post(path + "replay/", headers=metrics_headers).status_code == 401
        with psycopg.connect(dsn) as target:
            target.execute(
                "UPDATE hookstride_data.events SET status='failed' WHERE id=%s",
                (accepted.json()["id"],),
            )
        assert client.post(path + "replay/", headers=replay_headers).status_code == 201
        assert client.post(path + "replay/", headers=replay_headers).status_code == 200
        assert client.get(path, headers=replay_headers).status_code == 404
        assert scoped_resource_keys_available(project)
        management, management_raw = APIKey.issue(
            project=project, name="Management", scopes=["destinations:read", "usage:read"],
            expires_at=timezone.now() + timedelta(days=30),
        )
        project_keys()
        management_headers = {"Authorization": f"Bearer {management_raw}"}
        assert client.get(path, headers=management_headers).status_code == 404
        denied = client.post("/api/v2/events/", headers=management_headers, json=body)
        assert denied.status_code == 401
        management.revoke()
        replay.revoke()
        metrics.revoke()
        project_keys()
        assert client.get("/api/v2/stats/", headers=metrics_headers).status_code == 401
        assert client.post(path + "replay/", headers=replay_headers).status_code == 401
        with psycopg.connect(dsn) as target:
            target.execute(
                "UPDATE hookstride_data.projects SET config_generation=2 WHERE id=%s",
                (project.pk,),
            )
        assert not scoped_event_keys_available(project)
        assert not scoped_project_keys_available(project)
        assert not scoped_resource_keys_available(project)
    finally:
        # Drop only the test-added authority column, never a deployed schema.
        with psycopg.connect(dsn) as target:
            target.execute(
                "ALTER TABLE hookstride_data.projects DROP COLUMN delivery_authority_handoff_epoch",
            )


@pytest.mark.django_db(transaction=True)
def test_customer_auto_replay_is_plan_wide_and_not_pilot_selected(
    staging_project, settings, monkeypatch,
):
    from apps.destinations.auto_replay import replay_policy_identity
    from apps.destinations.models import ProjectReplayRuntime
    from apps.destinations.recovery_settings import snapshot

    projects = [(staging_project(), plan) for plan in ("free", "flex", "team") for _ in range(2)]
    # Legacy pilot may name any project; it must never grant a customer feature.
    settings.GO_DASHBOARD_PROJECT_ID = str(projects[2][0].pk)
    monkeypatch.setenv("HOOKSTRIDE_GO_STAGING_AUTO_REPLAY", "1")
    policies = {}
    for project, plan in projects:
        if plan != "free":
            ProjectSubscription.objects.create(
                project=project, provider="direct", plan_code=plan, status="active",
                metadata={"flex_credits": 100} if plan == "flex" else {},
            )
        endpoint = Endpoint.objects.create(
            project=project, name="Receiver", url="https://example.com/",
            auto_replay_trigger="scheduled_sweeps" if plan == "team" else "successful_delivery",
            auto_replay_max_replays={"free": 1, "flex": 3, "team": 10}[plan],
        )
        # A configured paid destination with no commissioned runtime remains
        # unavailable uniformly, even when it is the deprecated pilot.
        assert not eligible_for_auto_replay(project)
        assert not snapshot(project)["available"]
        project.django_admission_epoch = uuid4()
        project.save(update_fields=["django_admission_epoch"])
        config = read_locked_configuration(project.pk, b"x" * 32, None, fleet=True)
        assert config.disabled_reason is None
        if plan == "free":
            assert config.delivery_replay_policies == {}
            assert snapshot(project)["plan_max_replays_per_event"] == 0
            continue
        assert set(config.delivery_replay_policies) == {endpoint.pk}
        policies[project.pk] = config.delivery_replay_policies[endpoint.pk]
        # Fixture represents the independent, generation-bound worker readback.
        ProjectReplayRuntime.objects.create(
            project=project, handoff_epoch=project.django_admission_epoch, plan=plan,
            verified_until=timezone.now() + timedelta(minutes=2),
            policies={str(endpoint.pk): replay_policy_identity(endpoint)},
        )
        policy = snapshot(project)
        assert policy["available"] and policy["configurable"]
        assert policy["plan_max_replays_per_event"] == {"flex": 3, "team": 10}[plan]
        assert policy["destinations"][0]["effective"]
        assert eligible_for_auto_replay(project)

    assert len(set(policies.values())) == 4  # each tenant's policy is separately bound
    monkeypatch.setenv("HOOKSTRIDE_GO_STAGING_AUTO_REPLAY", "0")
    for project, plan in projects:
        config = read_locked_configuration(project.pk, b"x" * 32, None, fleet=True)
        assert config.disabled_reason is None
        assert bool(config.delivery_replay_policies) == (plan != "free")


@pytest.mark.django_db(transaction=True)
def test_test_studio_accepts_only_one_scoped_signed_event(
    staging_project, go_intake, monkeypatch, settings, tmp_path,
):
    go, dsn = go_intake
    project, foreign = staging_project(), staging_project()
    endpoint = Endpoint.objects.create(
        project=project, name="Studio fixture", url=f"https://{RECEIVER_HOST}/hookstride",
    )
    other = Endpoint.objects.create(
        project=foreign, name="Other scope fixture", url=f"https://{RECEIVER_HOST}/hookstride",
    )
    _, key = APIKey.issue(project=project, name="Studio fixture")
    _, other_key = APIKey.issue(project=foreign, name="Other scope fixture")
    monkeypatch.setenv(
        "HOOKSTRIDE_GO_DELIVERY_CONFIG_KEY", base64.b64encode(bytes(range(32))).decode(),
    )
    read_token = "whdr_" + "3b" * 32
    monkeypatch.setenv("HOOKSTRIDE_GO_DASHBOARD_READ_TOKEN", read_token)
    call_command("sync_go_project", project=project.id, enable_delivery=True)
    settings.GO_DASHBOARD_PROJECT_ID = str(project.id)
    settings.GO_DASHBOARD_ORIGIN = str(go.base_url)
    settings.GO_DASHBOARD_READ_TOKEN = read_token

    user = get_user_model().objects.create_user(username="studio-disposable-member")
    member = AccountMembership.objects.create(
        account=project.account, user=user, role=AccountMembership.Role.VIEWER,
    )
    _, token = ControlToken.issue(
        user=user, name="Studio", expires_at=timezone.now() + timedelta(minutes=5),
    )
    control = APIClient()
    control.credentials(HTTP_AUTHORIZATION=f"Bearer {token}")
    root = f"/control/v2/projects/{project.pk}/"
    test_route = root + f"destinations/{endpoint.pk}/go-test/"
    studio_route = test_route + "studio/"
    request_id = str(uuid4())
    probe_id = uuid4().hex
    payload_json = '{"probe_id":"' + probe_id + '","number":9007199254740993}'
    draft = {
        "request_id": request_id, "workflow": "test_studio_v1",
        "event_type": PROBE_EVENT, "payload_json": payload_json,
    }

    def send(url=studio_route, credential=key, body=draft):
        return control.post(url, body, format="json", HTTP_X_HOOKSTRIDE_DELIVERY_KEY=credential)

    assert send().status_code == 403
    assert control.get(root + "destinations/")["X-Hookstride-Test-Studio"] == "0"
    member.role = AccountMembership.Role.DEVELOPER
    member.save(update_fields=["role"])
    assert control.get(root + "destinations/")["X-Hookstride-Test-Studio"] == "v1"
    assert send(root + f"destinations/{other.pk}/go-test/studio/").status_code == 404
    assert send(credential=other_key).status_code == 400
    assert send(test_route).status_code == 400
    assert send(body={"request_id": request_id}).status_code == 400
    assert send(body={**draft, "payload_json": '{"x":NaN}'}).status_code == 400
    assert send(body={**draft, "event_type": "fixture\nnewline"}).status_code == 400

    accepted = send()
    assert accepted.status_code == 202, accepted.data
    event_id = accepted.data["id"]
    assert accepted.data == {
        "id": event_id, "project": str(project.id), "destination": str(endpoint.id),
        "workflow": "test_studio_v1", "request_id": request_id,
    }
    assert "no-store" in accepted["Cache-Control"]
    assert send().data == accepted.data
    changed = send(body={**draft, "payload_json": "{}"})
    assert changed.status_code == 409 and changed.data["code"] == "IDEMPOTENCY_KEY_CONFLICT"

    detail = root + f"events/{event_id}/"
    queued = control.get(detail)
    assert queued.status_code == 200, queued.data
    assert queued.data["payload"] == {"probe_id": probe_id, "number": 9007199254740993}
    assert queued.data["event_type"] == PROBE_EVENT
    assert not UsageMonthly.objects.filter(project=project).exists()  # Not Django intake.
    with signed_receiver_proxy(tmp_path, endpoint.signing_secret) as (proxy, ca, receipts):
        with subprocess.Popen(
            [os.environ["HOOKSTRIDE_DATA_PLANE_TEST_BINARY"], "deliver-project"],
            env={
                **os.environ,
                "HOOKSTRIDE_DATA_PLANE_DATABASE_URL": dsn,
                "HOOKSTRIDE_GO_DELIVERY_PROJECT_ID": str(project.id),
                "HOOKSTRIDE_GO_DELIVERY_EGRESS_PROXY": proxy,
                "SSL_CERT_FILE": str(ca),
            },
        ) as worker:
            try:
                deadline = time.monotonic() + 8
                while time.monotonic() < deadline and worker.poll() is None:
                    delivered = control.get(detail)
                    if delivered.data.get("status") == "delivered":
                        break
                    time.sleep(0.05)
                else:
                    pytest.fail("The scoped Studio event never reached the signed receiver.")
            finally:
                worker.terminate()
        with sqlite3.connect(receipts) as receiver:
            assert receiver.execute("SELECT probe_id, event_id FROM receipts").fetchall() == [
                (probe_id, event_id),
            ]
    assert control.get(root + "events/").data["count"] == 1


@pytest.mark.django_db(transaction=True)
def test_managed_default_forwarding_seals_over_102_source_connections(
    staging_project, settings, monkeypatch,
):
    from apps.controlplane.go_inbound_sync import seal_managed_sources
    from apps.ingress.models import EventRoute, IncomingSource

    settings.WEBHOOK_INGRESS_ENABLED = True
    settings.WEBHOOK_INGRESS_ENCRYPTION_KEY = base64.urlsafe_b64encode(b"x" * 32).decode()
    project = staging_project()
    settings.GO_DASHBOARD_PROJECT_ID = str(project.pk)
    endpoint = Endpoint.objects.create(project=project, name="Receiver", url="https://example.com")
    # Only public-edge availability is synthetic. Exercise the actual
    # scoped control API, provider secret validation, default route and sealing.
    monkeypatch.setattr(control_api, "shopify_ingest_origin", lambda _: "https://go.example.test")
    monkeypatch.setattr(control_api, "shopify_setup_available", lambda _: True)
    settings.HOOKSTRIDE_FREE_ACTIVE_SOURCE_LIMIT = 0
    settings.HOOKSTRIDE_FREE_ACTIVE_ROUTE_LIMIT = 0
    user = get_user_model().objects.create_user(username="source-breadth-owner")
    AccountMembership.objects.create(account=project.account, user=user, role="developer")
    _, raw = ControlToken.issue(
        user=user, name="Source breadth", expires_at=timezone.now() + timedelta(minutes=5),
    )
    control = APIClient()
    control.credentials(HTTP_AUTHORIZATION=f"Bearer {raw}")
    path = f"/control/v2/projects/{project.pk}/incoming/sources/"
    sources = []
    for index in range(105):
        secret = f"synthetic-shopify-key-{index}"
        created = control.post(path, {
            "provider": "shopify", "name": f"Account {index}", "routing": "rules",
            "signing_secret": secret, "default_destination": str(endpoint.pk),
        }, format="json")
        assert created.status_code == 201, created.data
        assert secret not in created.content.decode()
        assert created.data["default_route"]["is_source_default"] is True
        sources.append(IncomingSource.objects.get(pk=created.data["id"]))
    duplicate = control.post(path, {
        "provider": "shopify", "name": "Duplicate signing identity", "routing": "rules",
        "signing_secret": "synthetic-shopify-key-0", "default_destination": str(endpoint.pk),
    }, format="json")
    assert duplicate.status_code == 400
    assert IncomingSource.objects.filter(project=project).count() == 105
    peer = staging_project()
    peer_endpoint = Endpoint.objects.create(project=peer, name="Other", url="https://example.com")
    other = IncomingSource.objects.create(
        project=peer, provider="shopify", name="Other account", routing="rules",
        signing_secret="synthetic-other-key",
    )
    EventRoute.objects.create(
        source=other, endpoint=peer_endpoint, event_pattern="*", is_source_default=True,
    )
    key = b"x" * 32
    sealed = dict(seal_managed_sources(project.pk, key))
    assert set(sealed) == {source.pk for source in sources}
    for source in sources:
        body = sealed[source.pk]
        aad = f"hookstride:go-inbound:v1:{project.pk}:{source.pk}".encode("ascii")
        decoded = json.loads(AESGCM(key).decrypt(body[:12], body[12:], aad))
        assert decoded["routes"] == [{"event_pattern": "*", "destination": str(endpoint.pk)}]

def test_sanitized_production_ingress_requires_private_capability(settings, monkeypatch):
    settings.GO_DASHBOARD_ORIGIN = "http://hookstride-prod-managed-go-api-abc1234:8088"
    origin = "https://api.hookstride.com"
    capability = control_api._managed_ingress_capabilities
    public_headers = {
        "X-Hookstride-Managed-Ingress": "1",
        "X-Hookstride-API-Release": "abc1234",
        "X-Hookstride-Native-Setup": "checkout,sumsub",
    }
    direct_headers = {
        "X-Hookstride-Data-Plane": "go",
        "X-Hookstride-Managed-Ingress": "1",
        "X-Hookstride-Native-Setup": "checkout",
    }
    calls = []

    def private(request):
        calls.append(request)
        assert request.method == "POST" and not request.content
        expected = settings.GO_DASHBOARD_ORIGIN + control_api._UNASSIGNED_SOURCE_PATH
        assert str(request.url) == expected
        return httpx.Response(404, headers=direct_headers)

    with httpx.Client(transport=httpx.MockTransport(private)) as client:
        monkeypatch.setattr(control_api, "_ingress_edge", client)
        response = httpx.Response(404, headers=public_headers)
        assert capability(response, origin) == {"checkout"}
        assert len(calls) == 1
        assert capability(response, "https://foreign.example") is None
        stale = httpx.Response(404, headers={
            **public_headers, "X-Hookstride-API-Release": "aaaaaaa",
        })
        assert capability(stale, origin) is None
        duplicate = httpx.Response(404, headers=[
            *public_headers.items(), ("X-Hookstride-API-Release", "abc1234"),
        ])
        assert capability(duplicate, origin) is None
        assert len(calls) == 1
        direct_headers["X-Hookstride-Data-Plane"] = "django"
        assert capability(response, origin) is None
        assert len(calls) == 2
        cache_key = control_api._ingress_probe_cache_key("go-native-setup", origin)
        settings.GO_DASHBOARD_ORIGIN = "http://hookstride-prod-managed-go-api-bbb4444:8088"
        assert control_api._ingress_probe_cache_key("go-native-setup", origin) != cache_key
        assert capability(response, origin) is None
        assert len(calls) == 2
