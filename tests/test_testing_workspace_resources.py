"""Real disposable PostgreSQL/HTTP Testing resources; never Production mutations."""

import base64
import hashlib
import hmac
import json
import socket
from datetime import timedelta
from uuid import uuid4

import pytest
from django.db import IntegrityError, connection, transaction
from rest_framework.test import APIClient

from apps.controlplane.models import AccountMembership
from apps.ingress.models import (
    IncomingSource,
    TestingWorkspaceAPIKey,
    TestingWorkspaceDestination,
    TestingWorkspaceProject,
    TestingWorkspaceRoute,
    TestingWorkspaceSimulation,
    TestingWorkspaceSimulationDelivery,
    TestingWorkspaceSource,
)
from apps.webhooks.models import Account, APIKey, Endpoint, Event, Project
from tests.test_testing_workspace_api import client, project_url, workspace  # noqa: F401

pytestmark = pytest.mark.django_db


def setup_workspace(account, settings):
    settings.WEBHOOK_INGRESS_ENCRYPTION_KEY = base64.urlsafe_b64encode(b"t" * 32).decode()
    owner, _, _ = client(account, AccountMembership.Role.OWNER)
    created = owner.post(project_url(account), {"name": "Testing"}, format="json")
    assert created.status_code == 201
    testing_id = created.json()["id"]
    return owner, testing_id, project_url(account) + testing_id + "/"


def paid_testing_keys(account):
    from apps.controlplane.models import ProjectSubscription

    project = Project.objects.create(
        account=account, name="Paid fixture", slug="paid-testing-fixture",
    )
    return ProjectSubscription.objects.create(
        project=project, provider="manual", plan_code="flex", status="active",
        metadata={"flex_credits": 100},
    )


def create(owner, root, kind, data):
    response = owner.post(root + "resources/" + kind + "/", data, format="json")
    assert response.status_code == 201, response.data
    return response.json()


def test_testing_persisted_routing_transforms_signing_and_metadata_only(
    workspace, settings, monkeypatch,  # noqa: F811
):
    owner, testing_id, root = setup_workspace(workspace, settings)
    production = Project.objects.create(account=workspace, name="Production", slug="production")
    before = (Event.objects.count(), Endpoint.objects.count(), IncomingSource.objects.count())
    source = create(owner, root, "sources", {"name": "Sandbox source", "provider": "stripe"})[
        "resource"
    ]
    destination = create(
        owner,
        root,
        "destinations",
        {
            "name": "Simulated receiver",
            "url": "https://receiver.invalid/test",
            "signing_protocol": "standard",
        },
    )
    secret = destination["secret"]
    target = destination["resource"]
    route = create(
        owner,
        root,
        "routes",
        {
            "source_id": source["id"],
            "destination_id": target["id"],
            "event_pattern": "order.*",
            "conditions": {"mode": "all", "rules": [{"path": "paid", "op": "eq", "value": True}]},
            "payload_format": "mapped",
            "field_map": {"order": "payload.order_id"},
        },
    )["resource"]
    inventory = owner.get(root + "resources/").json()
    assert inventory["project_id"] == testing_id and inventory["environment"] == "testing"
    assert inventory["sources"] == [source] and inventory["destinations"] == [target]
    assert inventory["routes"] == [route] and secret not in json.dumps(inventory)
    assert owner.get(f"/control/v2/projects/{testing_id}/destinations/").status_code == 404
    data = {
        "request_id": str(uuid4()),
        "source_id": source["id"],
        "event_type": "order.paid",
        "payload": {"paid": True, "order_id": "fixture-1", "secret": "never-persist"},
        "http_status": 200,
    }
    def no_external_socket(sock, address):
        if sock.family in (socket.AF_INET, socket.AF_INET6):
            assert address[0] in {"127.0.0.1", "::1"}, "Testing attempted a network delivery"
        return real_connect(sock, address)

    real_connect = socket.socket.connect
    with monkeypatch.context() as patch:
        patch.setattr(socket.socket, "connect", no_external_socket)
        simulated = owner.post(root + "events/", data, format="json")
    assert simulated.status_code == 201, simulated.data
    result = simulated.json()
    assert result["receipt"]["project_id"] == testing_id
    output = result["preview"][0]
    assert not output["network_sent"] and json.loads(output["body"]) == {"order": "fixture-1"}
    headers = output["headers"]
    signed = (
        f"{headers['webhook-id']}.{headers['webhook-timestamp']}.".encode()
        + output["body"].encode()
    )
    expected = base64.b64encode(
        hmac.digest(base64.b64decode(secret[6:]), signed, "sha256")
    ).decode()
    assert headers["webhook-signature"] == "v1," + expected
    assert result["receipt"]["deliveries"][0]["status"] == "simulated_delivered"
    assert (
        result["receipt"]["deliveries"][0]["body_digest"]
        == hashlib.sha256(output["body"].encode()).hexdigest()
    )
    retry = owner.post(root + "events/", data, format="json")
    assert retry.status_code == 200 and retry.json()["preview"] == []
    assert (
        owner.post(
            root + "events/", {**data, "event_type": "order.other"}, format="json"
        ).status_code
        == 409
    )
    no_match = owner.post(
        root + "events/",
        {**data, "request_id": str(uuid4()), "payload": {"paid": False}},
        format="json",
    )
    assert no_match.status_code == 201 and no_match.json()["receipt"]["deliveries"] == []
    history = owner.get(root + "events/").json()["results"]
    assert len(history) == 2 and "never-persist" not in json.dumps(history)
    row = TestingWorkspaceSimulation.objects.get(pk=result["receipt"]["id"])
    assert row.expires_at - row.submitted_at == timedelta(hours=48)
    assert not hasattr(row, "payload")
    assert (
        Event.objects.count(),
        Endpoint.objects.count(),
        IncomingSource.objects.count(),
    ) == before
    assert Project.objects.filter(pk=production.pk).exists()
    assert TestingWorkspaceSimulationDelivery.objects.filter(simulation=row).count() == 1


def test_testing_key_audience_scope_rotation_revoke_and_cross_workspace(workspace, settings):  # noqa: F811
    owner, testing_id, root = setup_workspace(workspace, settings)
    assert owner.post(
        root + "resources/keys/",
        {"name": "Free", "scopes": ["events:write"], "expires_days": 1}, format="json",
    ).status_code == 403
    paid = paid_testing_keys(workspace)
    foreign_workspace = Account.objects.create(name="Foreign", slug="foreign-testing")
    foreign, foreign_id, foreign_root = setup_workspace(foreign_workspace, settings)
    destination = create(
        owner, root, "destinations", {"name": "One", "url": "https://receiver.invalid"}
    )["resource"]
    issued = create(
        owner, root, "keys", {"name": "Send", "scopes": ["events:write"], "expires_days": 30}
    )
    key_id, raw = issued["resource"]["id"], issued["secret"]
    assert raw.startswith("whtest_") and raw not in json.dumps(
        owner.get(root + "resources/").json()
    )
    assert (
        TestingWorkspaceAPIKey.objects.get(pk=key_id).key_hash
        == hashlib.sha256(raw.encode()).hexdigest()
    )
    key_client = APIClient()
    key_client.credentials(HTTP_AUTHORIZATION="Bearer " + raw)
    event = {
        "request_id": str(uuid4()),
        "destination_id": destination["id"],
        "event_type": "test.event",
        "payload": {},
    }
    assert key_client.post(root + "key-events/", event, format="json").status_code == 201
    assert key_client.get(root + "key-events/").status_code == 403
    assert key_client.post(foreign_root + "key-events/", event, format="json").status_code == 401
    assert key_client.get(root + "resources/").status_code == 401
    assert key_client.get("/control/v2/me/").status_code == 401
    prod = Project.objects.create(account=workspace, name="Production", slug="prod")
    _, production_key = APIKey.issue(project=prod, name="ordinary")
    ordinary = APIClient()
    ordinary.credentials(HTTP_AUTHORIZATION="Bearer " + production_key)
    assert ordinary.post(root + "key-events/", event, format="json").status_code == 401
    assert foreign.get(root + "resources/").status_code == 404
    assert (
        foreign.post(
            root + "resources/keys/",
            {"name": "Foreign", "scopes": ["events:write"], "expires_days": 30},
            format="json",
        ).status_code
        == 404
    )
    rotated = owner.post(
        root + "resources/keys/" + key_id + "/rotate/", {"confirm_id": key_id}, format="json"
    )
    assert rotated.status_code == 201
    assert key_client.post(root + "key-events/", event, format="json").status_code == 401
    new_key = rotated.json()
    key_client.credentials(HTTP_AUTHORIZATION="Bearer " + new_key["secret"])
    assert (
        key_client.post(
            root + "key-events/", {**event, "request_id": str(uuid4())}, format="json"
        ).status_code
        == 201
    )
    paid.status = "cancelled"
    paid.save(update_fields=["status"])
    assert key_client.post(root + "key-events/", event, format="json").status_code == 401
    paid.status = "active"
    paid.save(update_fields=["status"])
    assert key_client.get(root + "key-events/").status_code == 403
    new_id = new_key["resource"]["id"]
    assert (
        owner.delete(
            root + "resources/keys/" + new_id + "/", {"confirm_id": new_id}, format="json"
        ).status_code
        == 200
    )
    assert (
        key_client.post(
            root + "key-events/", {**event, "request_id": str(uuid4())}, format="json"
        ).status_code
        == 401
    )
    assert Event.objects.filter(endpoint__project=prod).count() == 0
    assert TestingWorkspaceProject.objects.filter(pk=foreign_id).exists()


def test_testing_route_scope_is_enforced_in_postgresql_and_api(workspace, settings):  # noqa: F811
    owner, testing_id, root = setup_workspace(workspace, settings)
    second = str(TestingWorkspaceProject.objects.create(account=workspace, name="Legacy Second").pk)
    second_root = project_url(workspace) + second + "/"
    source = create(owner, root, "sources", {"name": "Source", "provider": "custom"})["resource"]
    foreign = create(
        owner, second_root, "destinations", {"name": "Foreign", "url": "https://receiver.invalid"}
    )["resource"]
    assert (
        owner.post(
            root + "resources/routes/",
            {"source_id": source["id"], "destination_id": foreign["id"]},
            format="json",
        ).status_code
        == 404
    )
    assert (
        owner.patch(
            root + "resources/destinations/" + foreign["id"] + "/",
            {"name": "Foreign", "url": "https://receiver.invalid"},
            format="json",
        ).status_code
        == 404
    )
    if connection.vendor == "postgresql":
        with pytest.raises(IntegrityError), transaction.atomic():
            TestingWorkspaceRoute.objects.create(
                project_id=testing_id,
                source_id=source["id"],
                destination_id=foreign["id"],
            )
    assert TestingWorkspaceSource.objects.filter(pk=source["id"]).exists()
    assert TestingWorkspaceDestination.objects.filter(pk=foreign["id"]).exists()
    assert not TestingWorkspaceRoute.objects.exists()


def test_testing_key_read_only_and_48hour_detailed_retention(workspace, settings, monkeypatch):  # noqa: F811
    from django.utils import timezone

    from apps.ingress.testing_retention import prune_testing_simulation_metadata

    owner, testing_id, root = setup_workspace(workspace, settings)
    paid_testing_keys(workspace)
    destination = create(
        owner, root, "destinations", {"name": "One", "url": "http://sandbox.invalid"}
    )["resource"]
    payload = {
        "request_id": str(uuid4()),
        "destination_id": destination["id"],
        "event_type": "simulate.failure",
        "payload": {"value": "ephemeral"},
        "http_status": 503,
    }
    event = owner.post(root + "events/", payload, format="json")
    assert event.status_code == 201
    assert event.json()["receipt"]["deliveries"][0]["status"] == "simulated_retrying"
    receipt = TestingWorkspaceSimulation.objects.get(pk=event.json()["receipt"]["id"])
    read_key = create(
        owner, root, "keys", {"name": "Read", "scopes": ["events:read"], "expires_days": 30}
    )
    reader = APIClient()
    reader.credentials(HTTP_AUTHORIZATION="Bearer " + read_key["secret"])
    assert reader.get(root + "key-events/").status_code == 200
    assert (
        reader.post(
            root + "key-events/", {**payload, "request_id": str(uuid4())}, format="json"
        ).status_code
        == 403
    )
    cutoff = receipt.expires_at
    monkeypatch.setattr(timezone, "now", lambda: cutoff)
    assert reader.get(root + "key-events/").json()["results"] == []
    assert reader.get(root + "key-events/", {"after": str(receipt.pk)}).status_code == 404
    assert prune_testing_simulation_metadata() >= 1
    assert not TestingWorkspaceSimulationDelivery.objects.filter(simulation_id=receipt.pk).exists()
    assert TestingWorkspaceProject.objects.filter(pk=testing_id).exists()


def test_testing_resource_lifecycle_keeps_historical_metadata_and_sticky_scope(workspace, settings):  # noqa: F811
    owner, _, root = setup_workspace(workspace, settings)
    source = create(owner, root, "sources", {"name": "Source", "provider": "custom"})["resource"]
    destination = create(
        owner, root, "destinations", {"name": "Receiver", "url": "https://receiver.invalid"}
    )
    target = destination["resource"]
    route = create(
        owner, root, "routes", {"source_id": source["id"], "destination_id": target["id"]}
    )["resource"]
    data = {
        "request_id": str(uuid4()),
        "source_id": source["id"],
        "event_type": "test.event",
        "payload": {},
    }
    assert owner.post(root + "events/", data, format="json").status_code == 201
    edit_source = root + "resources/sources/" + source["id"] + "/"
    paused = owner.patch(
        edit_source, {"name": "Renamed", "provider": "custom", "is_active": False}, format="json"
    )
    assert paused.status_code == 200 and paused.json()["resource"]["is_active"] is False
    assert (
        owner.post(
            root + "events/", {**data, "request_id": str(uuid4())}, format="json"
        ).status_code
        == 404
    )
    assert (
        owner.patch(
            edit_source, {"name": "Renamed", "provider": "custom", "is_active": True}, format="json"
        ).status_code
        == 200
    )
    rotated = owner.post(
        root + "resources/destinations/" + target["id"] + "/rotate/",
        {"confirm_id": target["id"], "signing_protocol": "standard"},
        format="json",
    )
    assert rotated.status_code == 200 and rotated.json()["secret"] != destination["secret"]
    assert rotated.json()["resource"]["signing_protocol"] == "standard"
    assert (
        owner.delete(
            root + "resources/destinations/" + target["id"] + "/",
            {"confirm_id": str(uuid4())},
            format="json",
        ).status_code
        == 400
    )
    assert (
        owner.delete(
            root + "resources/destinations/" + target["id"] + "/",
            {"confirm_id": target["id"]},
            format="json",
        ).status_code
        == 204
    )
    assert not TestingWorkspaceRoute.objects.filter(pk=route["id"]).exists()
    logs = owner.get(root + "events/").json()["results"]
    assert len(logs) == 1 and logs[0]["deliveries"][0]["destination_id"] == target["id"]
    assert owner.delete(edit_source, {"confirm_id": source["id"]}, format="json").status_code == 204


def test_testing_metadata_recovery_retry_manual_scope_and_original_expiry(workspace, settings):  # noqa: F811
    from django.utils import timezone

    from apps.ingress.models import TestingWorkspaceSimulationAttempt

    owner, testing_id, root = setup_workspace(workspace, settings)
    receiver = create(
        owner, root, "destinations", {"name": "Receiver", "url": "https://fixture.invalid"}
    )["resource"]
    response = owner.post(
        root + "events/",
        {
            "request_id": str(uuid4()),
            "destination_id": receiver["id"],
            "event_type": "test.event",
            "payload": {"private": "do-not-store"},
            "http_status": 503,
        },
        format="json",
    )
    receipt = response.json()["receipt"]
    delivery = receipt["deliveries"][0]["id"]
    recovery = root + "recovery/" + delivery + "/"
    before = (Event.objects.count(), Endpoint.objects.count(), IncomingSource.objects.count())
    for _ in range(5):
        retry = {"request_id": str(uuid4()), "kind": "retry", "http_status": 503}
        result = owner.post(recovery, retry, format="json")
        assert result.status_code == 201 and result.json()["network_sent"] is False
    body = result.json()
    assert body["status"] == "simulated_failed" and body["retry_count"] == 5
    assert body["expires_at"] == receipt["expires_at"] and body["project_id"] == testing_id
    assert owner.post(recovery, retry, format="json").json()["already_recorded"] is True
    assert owner.post(recovery, {**retry, "http_status": 200}, format="json").status_code == 409
    assert (
        owner.post(recovery, {**retry, "request_id": str(uuid4())}, format="json").status_code
        == 400
    )
    assert (
        owner.post(
            recovery,
            {"request_id": str(uuid4()), "kind": "auto_sweep", "http_status": 200},
            format="json",
        ).status_code
        == 403
    )
    manual = owner.post(
        recovery, {"request_id": str(uuid4()), "kind": "manual", "http_status": 200}, format="json"
    )
    assert manual.status_code == 201 and manual.json()["status"] == "simulated_delivered"
    assert manual.json()["manual_count"] == 1
    history = owner.get(root + "events/").json()
    assert history["recovery_policy"]["plan"] == "free"
    assert history["results"][0]["deliveries"][0]["recovery"]["status"] == "simulated_delivered"
    assert "do-not-store" not in json.dumps(history)
    foreign_account = Account.objects.create(name="Recovery Foreign", slug="recovery-foreign")
    foreign, _, foreign_root = setup_workspace(foreign_account, settings)
    assert (
        foreign.post(
            foreign_root + "recovery/" + delivery + "/",
            {"request_id": str(uuid4()), "kind": "manual", "http_status": 200},
            format="json",
        ).status_code
        == 404
    )
    now = timezone.now()
    TestingWorkspaceSimulation.objects.filter(pk=receipt["id"]).update(
        submitted_at=now - timedelta(hours=49),
        expires_at=now - timedelta(hours=1),
    )
    assert owner.post(recovery, retry, format="json").status_code == 404
    TestingWorkspaceSimulation.objects.filter(pk=receipt["id"]).delete()
    assert not TestingWorkspaceSimulationAttempt.objects.exists()
    assert (
        Event.objects.count(),
        Endpoint.objects.count(),
        IncomingSource.objects.count(),
    ) == before


def test_testing_metadata_auto_rehearsal_plan_caps_and_recovery_evidence(workspace, settings):  # noqa: F811
    from apps.controlplane.models import ProjectSubscription

    owner, _, root = setup_workspace(workspace, settings)
    receiver = create(
        owner, root, "destinations", {"name": "Receiver", "url": "https://fixture.invalid"}
    )["resource"]
    other = create(owner, root, "destinations", {"name": "Other", "url": "https://other.invalid"})[
        "resource"
    ]
    prod = Project.objects.create(
        account=workspace, name="Synthetic plan fixture", slug="plan-fixture"
    )
    subscription = ProjectSubscription.objects.create(
        project=prod, provider="manual", plan_code="flex"
    )
    assert owner.get(root + "events/").json()["recovery_policy"]["max_auto_per_event"] == 3

    def event(target, status):
        response = owner.post(
            root + "events/",
            {
                "request_id": str(uuid4()),
                "destination_id": target["id"],
                "event_type": "test.event",
                "payload": {},
                "http_status": status,
            },
            format="json",
        )
        assert response.status_code == 201
        return response.json()["receipt"]["deliveries"][0]["id"]

    delivery = event(receiver, 400)
    endpoint = root + "recovery/" + delivery + "/"
    assert (
        owner.post(
            endpoint,
            {"request_id": str(uuid4()), "kind": "auto_sweep", "http_status": 400},
            format="json",
        ).status_code
        == 403
    )
    wrong = event(other, 200)

    def action(evidence):
        return owner.post(
            endpoint,
            {
                "request_id": str(uuid4()),
                "kind": "auto_recovery",
                "http_status": 400,
                "recovery_evidence": evidence,
            },
            format="json",
        )

    assert action(wrong).status_code == 400
    for _ in range(3):
        proof = event(receiver, 200)
        assert action(proof).status_code == 201
        if _ < 2:
            assert action(proof).status_code == 400
    assert action(event(receiver, 200)).status_code == 409
    subscription.plan_code = "team"
    subscription.save(update_fields=["plan_code"])
    assert owner.get(root + "events/").json()["recovery_policy"]["max_auto_per_event"] == 10
    for _ in range(7):
        assert (
            owner.post(
                endpoint,
                {"request_id": str(uuid4()), "kind": "auto_sweep", "http_status": 400},
                format="json",
            ).status_code
            == 201
        )
    assert (
        owner.post(
            endpoint,
            {"request_id": str(uuid4()), "kind": "auto_sweep", "http_status": 400},
            format="json",
        ).status_code
        == 409
    )


def test_testing_recovery_denies_viewer_revoked_membership_and_token_even_for_duplicate(
    workspace,  # noqa: F811
    settings,
):
    from django.utils import timezone

    from apps.controlplane.models import ControlToken
    from apps.ingress.models import TestingWorkspaceSimulationAttempt

    owner, _, root = setup_workspace(workspace, settings)
    receiver = create(
        owner,
        root,
        "destinations",
        {
            "name": "Recovery receiver",
            "url": "https://fixture.invalid",
        },
    )["resource"]
    simulation = owner.post(
        root + "events/",
        {
            "request_id": str(uuid4()),
            "destination_id": receiver["id"],
            "event_type": "test.event",
            "payload": {},
            "http_status": 400,
        },
        format="json",
    )
    assert simulation.status_code == 201
    delivery = simulation.json()["receipt"]["deliveries"][0]["id"]
    endpoint = root + "recovery/" + delivery + "/"
    payload = {"request_id": str(uuid4()), "kind": "manual", "http_status": 400}
    dev, membership, _ = client(workspace, AccountMembership.Role.DEVELOPER)
    viewer, _, _ = client(workspace, AccountMembership.Role.VIEWER)
    other, token_member, _ = client(workspace, AccountMembership.Role.DEVELOPER)

    def deny(actor, body, status, count):
        response = actor.post(endpoint, body, format="json")
        assert response.status_code == status, response.data
        assert "attempts" not in response.json()
        assert (
            TestingWorkspaceSimulationAttempt.objects.filter(delivery_id=delivery).count() == count
        )

    # The actual viewer cannot create or retrieve an attempt, even knowing an exact ID.
    deny(viewer, payload, 403, 0)
    assert dev.post(endpoint, payload, format="json").status_code == 201
    assert dev.post(endpoint, payload, format="json").json()["already_recorded"] is True
    deny(viewer, payload, 403, 1)
    membership.is_active = False
    membership.save(update_fields=["is_active"])
    deny(dev, payload, 404, 1)
    deny(dev, {**payload, "request_id": str(uuid4())}, 404, 1)

    # Another active developer legitimately records a second attempt, then loses the token.
    next_payload = {**payload, "request_id": str(uuid4())}
    assert other.post(endpoint, next_payload, format="json").status_code == 201
    assert other.post(endpoint, next_payload, format="json").json()["already_recorded"] is True
    assert (
        ControlToken.objects.filter(user_id=token_member.user_id, is_active=True).update(
            is_active=False,
            revoked_at=timezone.now(),
        )
        == 1
    )
    deny(other, next_payload, 401, 2)
    deny(other, {**payload, "request_id": str(uuid4())}, 401, 2)


def test_global_testing_resource_capacity_follows_plan(workspace, settings):  # noqa: F811
    from apps.controlplane.models import ProjectSubscription

    owner, _, root = setup_workspace(workspace, settings)
    for index in range(105):
        create(owner, root, "sources", {"name": f"Source {index}", "provider": "custom"})
    assert (
        owner.post(
            root + "resources/sources/", {"name": "Third", "provider": "custom"}, format="json"
        ).status_code
        == 201
    )
    paused = create(
        owner, root, "sources", {"name": "Paused", "provider": "custom", "is_active": False}
    )["resource"]
    path = root + "resources/sources/" + paused["id"] + "/"
    fields = {"name": "Paused", "provider": "custom", "is_active": True}
    assert owner.patch(path, fields, format="json").status_code == 200
    prod = Project.objects.create(
        account=workspace, name="Billing reference", slug="resource-billing-reference"
    )
    subscription = ProjectSubscription.objects.create(
        project=prod,
        provider="manual",
        plan_code="flex",
        status="active",
        metadata={"flex_credits": 100},
    )
    assert owner.patch(path, fields, format="json").status_code == 200
    subscription.status = "cancelled"
    subscription.save(update_fields=["status"])
    assert owner.get(root + "resources/").status_code == 200
    assert (
        owner.post(
            root + "resources/sources/", {"name": "New", "provider": "custom"}, format="json"
        ).status_code
        == 201
    )
    assert IncomingSource.objects.filter(project=prod).count() == 0

def test_testing_resource_capacity_uses_exact_plan_and_scope(workspace, settings):  # noqa: F811
    from apps.billing.workspace_entitlements import effective_resource_plan
    from apps.ingress.testing_workspace_resources import LIMITS, active_limit

    owner, project_id, root = setup_workspace(workspace, settings)
    paid_testing_keys(workspace)
    source = create(owner, root, "sources", {"name": "Source", "provider": "custom"})["resource"]
    destination = create(owner, root, "destinations", {
        "name": "Receiver", "url": "https://receiver.invalid", "is_active": False,
    })
    create(owner, root, "routes", {
        "source_id": source["id"], "destination_id": destination["resource"]["id"],
    })
    key = create(owner, root, "keys", {"name": "Key", "scopes": ["events:read"], "expires_days": 1})
    foreign_account = Account.objects.create(name="Capacity peer", slug="capacity-peer")
    foreign, _, foreign_root = setup_workspace(foreign_account, settings)
    create(foreign, foreign_root, "sources", {"name": "Foreign source", "provider": "stripe"})
    assert foreign.get(root + "resources/").status_code == 404
    viewer, _, _ = client(workspace, AccountMembership.Role.VIEWER)
    response = viewer.get(root + "resources/")
    assert response.status_code == 200
    data = response.json()
    assert data["project_id"] == project_id and data["can_manage"] is False
    plan = effective_resource_plan(workspace.pk)
    expected = {"sources": (1, 1), "destinations": (1, 0), "routes": (1, 1), "keys": (1, 1)}
    assert data["resource_capacity"] == {
        "plan": plan,
        "resources": {
            kind: {
                "total": total, "active": active,
                "active_limit": active_limit(kind, plan),
                "inventory_limit": LIMITS[kind],
                **({"active_limit_unlimited": True} if kind == "sources" else {}),
                **({"default_forwarding_active": 0, "custom_inventory_limit": 100}
                   if kind == "routes" else {}),
            }
            for kind, (total, active) in expected.items()
        },
    }
    assert destination["secret"] not in response.content.decode()
    assert key["secret"] not in response.content.decode()
    assert "Foreign source" not in response.content.decode()
    key_id = key["resource"]["id"]
    revoked = owner.delete(
        root + f"resources/keys/{key_id}/", {"confirm_id": key_id}, format="json",
    )
    assert revoked.status_code == 200
    counts = owner.get(root + "resources/").json()["resource_capacity"]["resources"]
    assert counts["keys"]["active"] == 0


def test_testing_default_forwarding_scales_without_custom_routes(workspace, settings):  # noqa: F811
    settings.HOOKSTRIDE_FREE_ACTIVE_ROUTE_LIMIT = 0
    owner, testing_id, root = setup_workspace(workspace, settings)
    before = (Event.objects.count(), Endpoint.objects.count(), IncomingSource.objects.count())
    destination = create(owner, root, "destinations", {
        "name": "Single simulated receiver", "url": "https://receiver.invalid",
    })["resource"]
    sources = []
    for index in range(105):
        source = create(owner, root, "sources", {
            "name": f"Provider account {index}", "provider": "stripe",
        })["resource"]
        route = create(owner, root, "routes", {
            "source_id": source["id"], "destination_id": destination["id"],
            "source_default": True,
        })["resource"]
        assert route["is_source_default"] is True
        sources.append(source)
    payload = {
        "source_id": sources[0]["id"], "destination_id": destination["id"],
        "source_default": True,
    }
    assert owner.post(root + "resources/routes/", payload, format="json").status_code == 400
    assert owner.post(root + "resources/routes/", {
        **payload, "event_pattern": "other.event",
    }, format="json").status_code == 400
    assert owner.post(root + "resources/routes/", {
        **payload, "source_default": False, "event_pattern": "custom.event",
    }, format="json").status_code == 409
    inventory = owner.get(root + "resources/").json()
    assert len(inventory["routes"]) == 105
    resources = inventory["resource_capacity"]["resources"]
    assert resources["sources"]["active_limit_unlimited"] is True
    assert resources["routes"]["active"] == 0
    assert resources["routes"]["default_forwarding_active"] == 105
    route_id = inventory["routes"][0]["id"]
    old = inventory["routes"][0]
    assert owner.patch(root + f"resources/routes/{route_id}/", {
        "source_id": old["source_id"], "destination_id": old["destination_id"],
        "event_pattern": "custom.event", "source_default": False,
    }, format="json").status_code == 409
    for source in (sources[0], sources[-1]):
        result = owner.post(root + "events/", {
            "request_id": str(uuid4()), "source_id": source["id"], "event_type": "order.paid",
            "payload": {"fixture": True}, "http_status": 200,
        }, format="json")
        assert result.status_code == 201, result.data
        saved = result.json()
        assert saved["receipt"]["project_id"] == testing_id
        assert len(saved["preview"]) == 1 and saved["preview"][0]["network_sent"] is False
    assert (
        Event.objects.count(), Endpoint.objects.count(), IncomingSource.objects.count()
    ) == before
