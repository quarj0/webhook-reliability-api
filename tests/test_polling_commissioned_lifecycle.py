"""Actual Django endpoint creation, fleet publication and restricted poll/ack."""

import base64
import hashlib
import json
import os
import subprocess
from contextlib import nullcontext
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch
from uuid import UUID, uuid4

import httpx
import psycopg
import pytest
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from django.contrib.auth import get_user_model
from django.db import IntegrityError, connection, transaction
from django.utils import timezone
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo
from psycopg.types.json import Jsonb
from rest_framework.test import APIClient

from apps.billing.go_escrow import GoEscrowConflict
from apps.billing.models import WorkspaceGoAllocation
from apps.billing.plan_policy import polling_consumer_group_limit
from apps.controlplane.go_fleet_commission import commission_workspace
from apps.controlplane.models import AccountMembership, ControlToken, ProjectSubscription
from apps.ingress.models import TestingWorkspaceProject as IsolatedTestingProject
from apps.projects.creation import create_project
from apps.webhooks.models import Account, APIKey, Endpoint, Project, UsageMonthly
from apps.webhooks.standard_webhooks import decode_secret
from tests.test_polling_control_api import FUNCTIONS

SCHEMA = (
    "schema.sql",
    "delivery_schema.sql",
    "single_commit.sql",
    "workspace_budget.sql",
    "polling_schema.sql",
    "polling_transport.sql",
    "polling_lease_schema.sql",
    "testing_budget.sql",
    "testing_receipt.sql",
    "inbound_mtls_bound.sql",
    "paid_pending_publisher_draft.sql",
    "delivery_claim_authority_draft.sql",
    "delivery_retention_authority.sql",
    "polling_control_authority.sql",
    "polling_runtime_authority.sql",
    "polling_role_readiness.sql",
    "polling_leases.sql",
    "polling_projection.sql",
)
PUBLISH = "publish_polling_projection(uuid,uuid,uuid,uuid,uuid,bigint,bigint,integer,jsonb)"
RUNTIME = (
    "polling_lease_runtime_ready(uuid)",
    "poll_runtime_lease_batch(bytea,uuid,uuid,uuid,integer,integer)",
    "poll_runtime_lease_ack(bytea,uuid,uuid,uuid,uuid,bigint)",
)


def _assert_global_plan_matrix(
    *, settings, go, pull, args, suffix, initial_client, initial_project_id,
    initial_destination_root, initial_grant_digest, poll,
):
    # The one installed publisher/runtime/control role is global:
    # no workspace or project-specific opt-in. Its per-tenant
    # projection must still bind the exact allocation and plan.
    settings.GO_DELIVERY_PROJECT_ID = ""
    settings.GO_DASHBOARD_PROJECT_ID = ""
    settings.GO_INBOUND_ORIGIN = f"https://{suffix}.example.invalid"
    settings.WEBHOOK_INGRESS_ENABLED = True
    settings.WEBHOOK_INGRESS_ENCRYPTION_KEY = (
        base64.urlsafe_b64encode(b"k" * 32).decode()
    )
    for index, (plan, expected_limit, projects_count) in enumerate((
        ("free", 1, 1), ("flex", 3, 2), ("team", 10, 2),
    )):
        assert polling_consumer_group_limit(plan) == expected_limit
        tenant = Account.objects.create(
            name=f"Independent {plan}", slug=f"poll-{suffix}-{index}",
        )
        children = [
            Project.objects.create(
                account=tenant, name=f"Project {n}",
                slug=f"poll-{suffix}-{index}-{n}", monthly_event_quota=500,
            )
            for n in range(1)
        ]
        # The actual Production Project constraint rejects legacy Testing
        # rows; the isolated Testing identity can coexist without Go ownership.
        with pytest.raises(IntegrityError), transaction.atomic():
            Project.objects.create(
                account=tenant, name="Invalid legacy Testing", slug=f"testing-{suffix}-{index}",
                environment=Project.Environment.TESTING,
            )
        testing_project = IsolatedTestingProject.objects.create(
            account=tenant, name="Isolated Testing",
        )
        if plan != "free":
            now = timezone.now()
            ProjectSubscription.objects.create(
                project=children[0], provider="direct", plan_code=plan,
                status=ProjectSubscription.Status.ACTIVE,
                current_period_end=now + timedelta(days=30) if plan == "team" else None,
                metadata={"flex_credits": 500} if plan == "flex" else {
                    "team_period_start": now.isoformat(), "team_period_used": 0,
                },
            )
        senders = {}
        for child in children:
            sender_key, raw_key = APIKey.issue(project=child, name="Matrix sender")
            assert sender_key.matches(raw_key)
            senders[child.pk] = bytes.fromhex(sender_key.key_hash)
        member = get_user_model().objects.create_user(username=f"poll-{suffix}-{index}")
        membership = AccountMembership.objects.create(
            account=tenant, user=member, role="developer",
        )
        _, session = ControlToken.issue(
            user=member, name="Fixture", expires_at=timezone.now() + timedelta(hours=1),
        )
        tenant_client = APIClient()
        tenant_client.credentials(HTTP_AUTHORIZATION=f"Bearer {session}")
        tenant_args = {**args, "workspace_id": tenant.pk}
        assert commission_workspace(go, **tenant_args) == "activated"
        assert not Project.objects.filter(pk=testing_project.pk).exists()
        assert go.execute(
            "SELECT id FROM hookstride_data.projects WHERE id=%s", (testing_project.pk,),
        ).fetchone() is None
        assert set(WorkspaceGoAllocation.objects.get(
            workspace_id=tenant.pk, consumed__isnull=True,
        ).project_ids) == {str(child.pk) for child in children}
        seen_streams = []
        for child in children:
            child_root = f"/control/v2/projects/{child.pk}/destinations/"
            inventory = tenant_client.get(child_root)
            assert inventory.status_code == 200, inventory.data
            assert (
                inventory.headers["X-Hookstride-Polling-Consumer-Group-Limit"]
                == str(expected_limit)
            )
            assert inventory.headers["X-Hookstride-Standard-Webhooks"] == "1"
            # No real DNS/receiver call: the API serializer still runs,
            # but public hostname resolution is an isolated test seam.
            with patch("apps.webhooks.security.socket.getaddrinfo",
                       return_value=[(2, 1, 6, "", ("8.8.8.8", 443))]):
                standard = tenant_client.post(child_root, {
                    "name": "Standard fixture",
                    "url": "https://standard.example.invalid/webhook",
                    "signing_protocol": "standard_webhooks",
                }, format="json")
            assert standard.status_code == 201, standard.data
            assert len(decode_secret(standard.data["signing_secret"])) == 32
            # A global capable-edge response is the infrastructure
            # seam; no tenant UUID is configured here. The real API
            # persists and projects the exact Standard source.
            source_url = f"/control/v2/projects/{child.pk}/incoming/sources/"
            source_secret = "whsec_" + base64.b64encode(b"s" * 32).decode()
            edge_headers = {
                "X-Hookstride-Data-Plane": "go",
                "X-Hookstride-Managed-Ingress": "1",
                "X-Hookstride-Native-Setup": "checkout,sumsub,standard_webhooks",
            }
            with patch(
                "apps.ingress.control_api._ingress_edge.stream",
                return_value=nullcontext(httpx.Response(404, headers=edge_headers)),
            ):
                source_inventory = tenant_client.get(source_url)
                assert source_inventory.status_code == 200, source_inventory.data
                assert "standard_webhooks" in (
                    source_inventory.data["native_setup_providers"]
                )
                source = tenant_client.post(source_url, {
                    "name": "Standard inbound", "provider": "standard_webhooks",
                    "routing": "rules",
                    "default_destination": standard.data["destination"]["id"],
                    "signing_secret": source_secret,
                }, format="json")
            assert source.status_code == 201, source.data
            assert source_secret.encode() not in source.content
            source_id = UUID(source.data["id"])
            stream = tenant_client.post(child_root, {
                "name": "Polling fixture", "transport": "polling",
            }, format="json")
            assert stream.status_code == 201, stream.data
            stream_id = UUID(stream.data["destination"]["id"])
            assert commission_workspace(go, **tenant_args) == "refreshed"
            [sealed_source] = go.execute(
                "SELECT config FROM hookstride_data.inbound_source_configs "
                "WHERE id=%s AND project_id=%s",
                (source_id, child.pk),
            ).fetchone()
            aad = f"hookstride:go-inbound:v1:{child.pk}:{source_id}".encode("ascii")
            decoded = json.loads(AESGCM(args["inbound_key"]).decrypt(
                sealed_source[:12], sealed_source[12:], aad,
            ))
            assert decoded["provider"] == "standard_webhooks"
            assert decoded["secret"] == source_secret
            assert decoded["routes"] == [{
                "event_pattern": "*", "destination": standard.data["destination"]["id"],
            }]
            consumer_url = f"{child_root}{stream_id}/polling/consumers/"
            assert tenant_client.get(consumer_url).data["group_limit"] == expected_limit
            for n in range(1, expected_limit):
                made = tenant_client.post(
                    consumer_url, {"name": f"Group {n}"}, format="json",
                )
                assert made.status_code == 201, made.data
            overflow = tenant_client.post(
                consumer_url, {"name": "Overflow"}, format="json",
            )
            assert overflow.status_code == 409, overflow.data
            assert tenant_client.get(consumer_url).data["group_count"] == expected_limit
            assert initial_client.get(child_root).status_code == 404
            assert tenant_client.get(initial_destination_root).status_code == 404
            [default_group] = [
                g for g in tenant_client.get(consumer_url).data["groups"]
                if g["name"] == "default"
            ]
            group = UUID(default_group["id"])
            with pytest.raises(psycopg.Error):
                pull.execute(poll, (initial_grant_digest, child.pk, stream_id, group))
            for sibling, sibling_stream, sibling_group, sibling_digest in seen_streams:
                with pytest.raises(psycopg.Error):
                    pull.execute(poll, (sibling_digest, child.pk, stream_id, group))
                foreign = consumer_url.replace(str(child.pk), str(sibling))
                assert tenant_client.get(foreign).status_code == 404
                assert tenant_client.get(
                    f"/control/v2/projects/{child.pk}/destinations/"
                    f"{sibling_stream}/polling/consumers/{sibling_group}/credentials/"
                ).status_code == 404
            credentials = f"{consumer_url}{group}/credentials/"
            minted = tenant_client.post(
                credentials, {"allow_read": True, "allow_ack": True}, format="json",
            )
            assert minted.status_code == 201, minted.data
            stream_digest = hashlib.sha256(minted.data["token"].encode()).digest()
            result = go.execute(
                "SELECT * FROM hookstride_data.accept_single_event(%s,%s,%s,%s,%s,%s)",
                (senders[child.pk], str(stream_id), "matrix-event",
                 hashlib.sha256(b"matrix").digest(), "fixture.matrix",
                 Jsonb({"n": index})),
            ).fetchone()
            assert result[1] is True and result[2] is not None
            [leased] = pull.execute(
                poll, (stream_digest, child.pk, stream_id, group),
            ).fetchall()
            assert leased[0] == 1 and leased[3] == {"n": index}
            assert pull.execute(
                "SELECT hookstride_data.poll_runtime_lease_ack(%s,%s,%s,%s,%s,1)",
                (stream_digest, child.pk, stream_id, group, leased[5]),
            ).fetchone() == (1,)
            seen_streams.append((child.pk, stream_id, group, stream_digest))
            if projects_count > 1 and len(children) == 1:
                allocation = WorkspaceGoAllocation.objects.get(
                    workspace_id=tenant.pk, consumed__isnull=True,
                )
                statement = (
                    "SELECT allocation_id, allocation_epoch, allocated, consumed "
                    "FROM hookstride_data.workspace_intake_grants WHERE allocation_id=%s"
                )
                before = go.execute(statement, (allocation.pk,)).fetchone()
                sibling = create_project(
                    account_id=tenant.pk, name="New sibling", slug=f"new-{suffix}-{index}",
                )
                key, _ = APIKey.issue(project=sibling, name="Sibling sender")
                senders[sibling.pk] = bytes.fromhex(key.key_hash)
                usage = UsageMonthly.objects.create(
                    project=sibling, period_start=allocation.month, events_ingested=1,
                )
                with pytest.raises(GoEscrowConflict, match="Existing project history"):
                    commission_workspace(go, **tenant_args)
                sibling.refresh_from_db()
                assert sibling.django_admission_epoch is None
                allocation.refresh_from_db()
                assert allocation.project_ids == [str(child.pk)]
                usage.delete()
                go.execute(
                    "INSERT INTO hookstride_data.projects "
                    "(id, active, monthly_limit, config_expires_at) "
                    "VALUES (%s, false, 0, clock_timestamp()+interval '1 hour')",
                    (sibling.pk,),
                )
                with pytest.raises(GoEscrowConflict, match="different target ownership"):
                    commission_workspace(go, **tenant_args)
                sibling.refresh_from_db()
                assert sibling.django_admission_epoch is None
                go.execute("DELETE FROM hookstride_data.projects WHERE id=%s", (sibling.pk,))
                sibling_subscription = ProjectSubscription.objects.get(project=sibling)
                for external in (
                    ProjectSubscription.Provider.RAPIDAPI, ProjectSubscription.Provider.JOJAPI,
                ):
                    sibling_subscription.provider = external
                    sibling_subscription.save(update_fields=["provider"])
                    with pytest.raises(GoEscrowConflict, match="External billing"):
                        commission_workspace(go, **tenant_args)
                    sibling.refresh_from_db()
                    allocation.refresh_from_db()
                    assert sibling.django_admission_epoch is None
                    assert allocation.project_ids == [str(child.pk)]
                    assert go.execute(statement, (allocation.pk,)).fetchone() == before
                    assert go.execute(
                        "SELECT id FROM hookstride_data.projects WHERE id=%s", (sibling.pk,),
                    ).fetchone() is None
                sibling_subscription.provider = ProjectSubscription.Provider.DIRECT
                sibling_subscription.save(update_fields=["provider"])
                paid = ProjectSubscription.objects.get(project=child)
                paid.status = ProjectSubscription.Status.CANCELLED
                paid.save(update_fields=["status"])
                with pytest.raises(GoEscrowConflict, match="same open paid fleet reservation"):
                    commission_workspace(go, **tenant_args)
                sibling.refresh_from_db()
                allocation.refresh_from_db()
                assert sibling.django_admission_epoch is None
                assert allocation.project_ids == [str(child.pk)]
                assert go.execute(statement, (allocation.pk,)).fetchone() == before
                paid.status = ProjectSubscription.Status.ACTIVE
                paid.save(update_fields=["status"])
                # Failure between source freeze and target membership must not
                # open a second grant or disturb the existing stream.
                with patch(
                    "apps.controlplane.go_fleet_commission.publish_inactive_paid_project_shells",
                    side_effect=GoEscrowConflict("Interrupted publication"),
                ), pytest.raises(GoEscrowConflict, match="Interrupted publication"):
                    commission_workspace(go, **tenant_args)
                sibling.refresh_from_db()
                assert sibling.django_admission_epoch == allocation.pk
                assert go.execute(
                    "SELECT id FROM hookstride_data.projects WHERE id=%s", (sibling.pk,),
                ).fetchone() is None
                assert commission_workspace(go, **tenant_args) == "activated"
                allocation.refresh_from_db()
                assert set(allocation.project_ids) == {str(child.pk), str(sibling.pk)}
                assert go.execute(statement, (allocation.pk,)).fetchone() == before
                assert commission_workspace(go, **tenant_args) == "refreshed"
                assert go.execute(statement, (allocation.pk,)).fetchone() == before
                children.append(sibling)

            # Scope cannot be exchanged across unrelated workspaces.
            assert tenant_client.get(
                consumer_url.replace(str(child.pk), str(initial_project_id))
            ).status_code == 404
        membership.is_active = False
        membership.save(update_fields=["is_active"])
        assert tenant_client.get(child_root).status_code == 404
        assert tenant_client.post(child_root, {
            "name": "After revocation", "transport": "polling",
        }, format="json").status_code == 404


@pytest.mark.django_db(transaction=True)
def test_actual_polling_destination_lifecycle_across_django_and_go(settings):
    dsn = os.environ.get("HOOKSTRIDE_DATA_PLANE_TEST_DATABASE_URL")
    if not dsn or connection.vendor != "postgresql":
        pytest.skip("Requires two PostgreSQL disposable fixtures.")
    params = conninfo_to_dict(dsn)
    assert params["host"] == "127.0.0.1" and params["dbname"] == "hookstride_data_plane_test"
    suffix = uuid4().hex[:12]
    database = "hookstride_polling_lifecycle_" + suffix
    worker, legacy, publisher, control = [
        "polling_lifecycle_" + name + "_" + suffix
        for name in ("worker", "legacy", "publisher", "control")
    ]
    runtime = "hookstride_go_polling_runtime"
    password = "disposable-polling-lifecycle-fixture-only"
    created_roles = []
    created_database = False
    admin = psycopg.connect(dsn, autocommit=True)
    try:
        admin.execute(
            sql.SQL("CREATE DATABASE {} TEMPLATE template0 ENCODING 'UTF8'").format(
                sql.Identifier(database),
            )
        )
        created_database = True
        fixture_dsn = make_conninfo(dsn, dbname=database)

        def role_dsn(role):
            return make_conninfo(fixture_dsn, user=role, password=password)

        def role(name, functions, go):
            # Never remove or modify an existing role. Only uniquely created
            # fixture roles (plus the reserved runtime name in this test) are cleaned up.
            admin.execute(
                sql.SQL(
                    "CREATE ROLE {} LOGIN PASSWORD {} NOSUPERUSER NOCREATEDB NOCREATEROLE "
                    "NOINHERIT NOREPLICATION NOBYPASSRLS"
                ).format(sql.Identifier(name), sql.Literal(password))
            )
            created_roles.append(name)
            go.execute(
                sql.SQL("GRANT USAGE ON SCHEMA hookstride_data TO {}").format(
                    sql.Identifier(name),
                )
            )
            for signature in functions:
                go.execute(
                    sql.SQL("GRANT EXECUTE ON FUNCTION hookstride_data.{} TO {}").format(
                        sql.SQL(signature),
                        sql.Identifier(name),
                    )
                )

        with psycopg.connect(fixture_dsn, autocommit=True) as go:
            for filename in SCHEMA:
                go.execute(
                    (Path(__file__).resolve().parents[1] / "dataplane" / filename).read_text(),
                    prepare=False,
                )
            role(worker, ("prune_commissioned_history(uuid)",), go)
            role(legacy, (), go)
            role(publisher, (PUBLISH,), go)
            role(control, FUNCTIONS, go)
            role(runtime, RUNTIME, go)
            go.execute(
                "INSERT INTO hookstride_data.compatible_delivery_logins "
                "VALUES (to_regrole(%s)::oid)",
                (worker,),
            )
            identity = go.execute(
                "SELECT id FROM hookstride_data.workspace_escrow_authority WHERE singleton",
            ).fetchone()[0]
            go.execute("""ALTER TABLE hookstride_data.destinations
                DROP CONSTRAINT go_destination_http_transport_only,
                ADD CONSTRAINT go_destination_transport_valid CHECK(transport IN ('http','polling'))
            """)
            with (
                psycopg.connect(role_dsn(runtime), autocommit=True) as pull,
                psycopg.connect(role_dsn(publisher), autocommit=True) as projection,
            ):
                assert pull.execute(
                    "SELECT hookstride_data.polling_lease_runtime_ready(%s)",
                    (identity,),
                ).fetchone() == (True,)
                account = Account.objects.create(name="Fixture", slug="polling-" + suffix)
                project = Project.objects.create(
                    account=account,
                    name="Fixture",
                    slug="polling-" + suffix,
                )
                sender, raw_sender = APIKey.issue(project=project, name="Sender")
                assert sender.matches(raw_sender)
                # The production key issuer persists the canonical digest that
                # fleet publication consumes; do not reimplement credential hashing.
                digest = bytes.fromhex(sender.key_hash)
                user = get_user_model().objects.create_user(username="polling-" + suffix)
                AccountMembership.objects.create(account=account, user=user, role="developer")
                _, token = ControlToken.issue(
                    user=user,
                    name="Fixture",
                    expires_at=timezone.now() + timedelta(hours=1),
                )
                client = APIClient()
                client.credentials(HTTP_AUTHORIZATION=f"Bearer {token}")
                settings.GO_POLLING_TARGET_ID = str(identity)
                settings.GO_POLLING_CONTROL_DATABASE_URL = role_dsn(control)
                args = {
                    "workspace_id": account.pk,
                    "expected_target_id": identity,
                    "worker_login": worker,
                    "legacy_login": legacy,
                    "publisher_login": publisher,
                    "delivery_key": b"d" * 32,
                    "inbound_key": b"i" * 32,
                    "polling_publisher": projection,
                }
                assert commission_workspace(go, **args) == "activated"
                destination_root = f"/control/v2/projects/{project.pk}/destinations/"
                assert (
                    client.get(destination_root).headers[
                        "X-Hookstride-Polling-Consumer-Group-Limit"
                    ]
                    == "1"
                )
                result = client.post(
                    destination_root,
                    {"name": "Private ERP", "transport": "polling"},
                    format="json",
                )
                assert result.status_code == 201, result.data
                assert "signing_secret" not in result.data
                destination = UUID(result.data["destination"]["id"])
                assert commission_workspace(go, **args) == "refreshed"
                detail = destination_root + str(destination) + "/"
                groups = client.get(detail + "polling/consumers/")
                assert groups.status_code == 200, groups.data
                assert groups.data["group_count"] == groups.data["group_limit"] == 1
                [default] = groups.data["groups"]
                assert default["name"] == "default"
                consumer = UUID(default["id"])
                credential_root = detail + f"polling/consumers/{consumer}/credentials/"
                issued = client.post(
                    credential_root,
                    {"allow_read": True, "allow_ack": True},
                    format="json",
                )
                assert issued.status_code == 201, issued.data
                raw = issued.data["token"]
                grant_digest = hashlib.sha256(raw.encode()).digest()
                assert raw not in client.get(credential_root).content.decode()

                # An ordinary config refresh preserves unchanged transport
                # even if the separate publisher temporarily fails. A changed
                # or stale projection still fences before publication.
                go.execute(
                    sql.SQL("REVOKE EXECUTE ON FUNCTION hookstride_data.{} FROM {}").format(
                        sql.SQL(PUBLISH),
                        sql.Identifier(publisher),
                    )
                )
                with pytest.raises(psycopg.Error):
                    commission_workspace(go, **args)
                assert (
                    go.execute(
                        "SELECT polling_admission_epoch FROM hookstride_data.projects WHERE id=%s",
                        (project.pk,),
                    ).fetchone()[0]
                    is not None
                )
                assert (
                    pull.execute(
                        "SELECT * FROM hookstride_data.poll_runtime_lease_batch"
                        "(%s,%s,%s,%s,10,262144)",
                        (grant_digest, project.pk, destination, consumer),
                    ).fetchall()
                    == []
                )
                go.execute(
                    sql.SQL("GRANT EXECUTE ON FUNCTION hookstride_data.{} TO {}").format(
                        sql.SQL(PUBLISH),
                        sql.Identifier(publisher),
                    )
                )
                assert commission_workspace(go, **args) == "refreshed"

                # Use the actual single-event acceptance primitive and redispatch
                # on the restricted consumer login. No HTTP outbox or extra quota.
                payload = Jsonb({"fixture": "accepted"})
                accepted = go.execute(
                    "SELECT * FROM hookstride_data.accept_single_event(%s,%s,%s,%s,%s,%s)",
                    (
                        digest,
                        str(destination),
                        "event-1",
                        hashlib.sha256(b"fixture").digest(),
                        "fixture.event",
                        payload,
                    ),
                ).fetchone()
                assert accepted[1] is True and accepted[2] is not None
                assert go.execute(
                    "SELECT count(*) FROM hookstride_data.delivery_outbox WHERE scope_project=%s",
                    (project.pk,),
                ).fetchone() == (0,)
                usage = go.execute(
                    "SELECT consumed FROM hookstride_data.workspace_intake_grants "
                    "WHERE workspace_id=%s",
                    (account.pk,),
                ).fetchone()
                assert usage == (1,)
                backlog = client.get(detail + "polling/consumers/").data["groups"][0]
                assert backlog["lag"] == backlog["retained_backlog"] == "1"
                assert backlog["oldest_unacknowledged_age_seconds"] >= 0
                assert backlog["last_fetch_at"] is None
                poll = (
                    "SELECT * FROM hookstride_data.poll_runtime_lease_batch(%s,%s,%s,%s,10,262144)"
                )
                [first] = pull.execute(
                    poll, (grant_digest, project.pk, destination, consumer)
                ).fetchall()
                assert first[0] == 1 and first[3] == {"fixture": "accepted"}
                # The same active lease is exclusive; concurrent pickup does
                # not deliver duplicate work until that lease expires.
                assert (
                    pull.execute(poll, (grant_digest, project.pk, destination, consumer)).fetchall()
                    == []
                )
                assert pull.execute(
                    "SELECT hookstride_data.poll_runtime_lease_ack(%s,%s,%s,%s,%s,1)",
                    (grant_digest, project.pk, destination, consumer, first[5]),
                ).fetchone() == (1,)
                assert (
                    pull.execute(poll, (grant_digest, project.pk, destination, consumer)).fetchall()
                    == []
                )
                progress = client.get(detail + "polling/consumers/").data["groups"][0]
                assert progress["lag"] == progress["retained_backlog"] == "0"
                assert progress["oldest_unacknowledged_age_seconds"] is None
                assert progress["last_fetch_at"] and progress["last_ack_at"]
                assert (
                    go.execute(
                        "SELECT consumed FROM hookstride_data.workspace_intake_grants "
                        "WHERE workspace_id=%s",
                        (account.pk,),
                    ).fetchone()
                    == usage
                )
                assert client.patch(detail, {"is_active": False}, format="json").status_code == 200
                go.execute(
                    sql.SQL("REVOKE EXECUTE ON FUNCTION hookstride_data.{} FROM {}").format(
                        sql.SQL(PUBLISH),
                        sql.Identifier(publisher),
                    )
                )
                with pytest.raises(psycopg.Error):
                    commission_workspace(go, **args)
                assert go.execute(
                    "SELECT polling_admission_epoch FROM hookstride_data.projects WHERE id=%s",
                    (project.pk,),
                ).fetchone() == (None,)
                with pytest.raises(psycopg.Error):
                    pull.execute(poll, (grant_digest, project.pk, destination, consumer))
                go.execute(
                    sql.SQL("GRANT EXECUTE ON FUNCTION hookstride_data.{} TO {}").format(
                        sql.SQL(PUBLISH),
                        sql.Identifier(publisher),
                    )
                )
                assert commission_workspace(go, **args) == "refreshed"
                assert (
                    client.post(
                        credential_root + issued.data["id"] + "/revoke/",
                        {},
                        format="json",
                    ).status_code
                    == 204
                )
                assert (
                    client.get(detail + "polling/consumers/").data["groups"][0][
                        "acknowledged_position"
                    ]
                    == "1"
                )
                assert client.delete(detail).status_code == 409
                assert (
                    client.patch(
                        detail, {"name": "Renamed ERP", "is_active": True}, format="json"
                    ).status_code
                    == 200
                )
                assert commission_workspace(go, **args) == "refreshed"
                assert go.execute(
                    "SELECT name FROM hookstride_data.destinations WHERE project_id=%s AND id=%s",
                    (project.pk, destination),
                ).fetchone() == ("Renamed ERP",)
                reopened = client.get(detail + "polling/consumers/").data
                assert reopened["group_count"] == 1
                assert reopened["groups"][0]["id"] == str(consumer)
                assert reopened["groups"][0]["acknowledged_position"] == "1"
                with pytest.raises(psycopg.Error):
                    pull.execute(poll, (grant_digest, project.pk, destination, consumer))

                _assert_global_plan_matrix(
                    settings=settings, go=go, pull=pull, args=args, suffix=suffix,
                    initial_client=client, initial_project_id=project.pk,
                    initial_destination_root=destination_root,
                    initial_grant_digest=grant_digest, poll=poll,
                )
    finally:
        admin.close()
        # Only the uniquely created loopback test database and roles are removed.
        with psycopg.connect(dsn, autocommit=True) as cleanup:
            if created_database:
                cleanup.execute(sql.SQL("DROP DATABASE {}").format(sql.Identifier(database)))
            for name in reversed(created_roles):
                cleanup.execute(sql.SQL("DROP ROLE {}").format(sql.Identifier(name)))


@pytest.mark.django_db(transaction=True)
def test_production_polling_requires_separate_transport_receipt_and_exact_roles():
    dsn = os.environ.get("HOOKSTRIDE_DATA_PLANE_TEST_DATABASE_URL")
    if not dsn or connection.vendor != "postgresql":
        pytest.skip("Requires two PostgreSQL disposable fixtures.")
    params = conninfo_to_dict(dsn)
    assert params["host"] == "127.0.0.1" and params["dbname"] == "hookstride_data_plane_test"
    root = Path(__file__).resolve().parents[1]
    worker, legacy, publisher = (
        "hookstride_go_fleet_worker", "hookstride_go_fleet_legacy", "hookstride_go_fleet_publisher",
    )
    control, runtime = "hookstride_go_polling_control", "hookstride_go_polling_runtime"
    password = "polling-production-shape-disposable-fixture"
    created = []
    with psycopg.connect(dsn, autocommit=True) as admin:
        admin.execute("CREATE DATABASE hookstride TEMPLATE template0 ENCODING 'UTF8'")
        try:
            fixture = make_conninfo(dsn, dbname="hookstride")

            def render(filename, identity, *, production=True):
                args = ["bash", str(root / "deploy" / "go-staging" / filename)]
                if production:
                    args.append("--production")
                raw = subprocess.check_output([*args, str(identity)], text=True, timeout=15)
                return "\n".join(line for line in raw.splitlines() if not line.startswith("\\"))

            with psycopg.connect(fixture, autocommit=True) as owner:
                for filename in SCHEMA:
                    owner.execute((root / "dataplane" / filename).read_text(), prepare=False)
                for name in (worker, legacy, publisher, control, runtime):
                    admin.execute(sql.SQL("CREATE ROLE {} LOGIN PASSWORD {}").format(
                        sql.Identifier(name), sql.Literal(password),
                    ))
                    created.append(name)
                owner.execute(
                    "GRANT EXECUTE ON FUNCTION hookstride_data.prune_commissioned_history(uuid)"
                    " TO hookstride_go_fleet_worker",
                )
                owner.execute(
                    "INSERT INTO hookstride_data.compatible_delivery_logins VALUES"
                    " ('hookstride_go_fleet_worker'::regrole::oid)",
                )
                identity, = owner.execute(
                    "SELECT id FROM hookstride_data.workspace_escrow_authority WHERE singleton",
                ).fetchone()
                install = "render-polling-role-install.sh"
                activate = "render-polling-transport-activate.sh"
                # The default staging renderer refuses this production-named DB.
                with pytest.raises(psycopg.Error, match="unverified fleet target"):
                    owner.execute(render(install, identity, production=False), prepare=False)
                owner.execute("ROLLBACK")
                owner.execute(render(install, identity), prepare=False)

                def login(name):
                    return psycopg.connect(
                        make_conninfo(fixture, user=name, password=password), autocommit=True,
                    )

                with (
                    login(runtime) as pull,
                    login(publisher) as projection,
                    login(control) as manager,
                ):
                    prepared = "SELECT hookstride_data.polling_lease_runtime_ready(%s)"
                    public = "SELECT hookstride_data.polling_lease_public_ready(%s)"
                    publish_ready = "SELECT hookstride_data.polling_publisher_ready(%s)"
                    assert pull.execute(prepared, (uuid4(),)).fetchone() == (False,)
                    assert pull.execute(prepared, (identity,)).fetchone() == (True,)
                    assert pull.execute(public, (identity,)).fetchone() == (False,)
                    assert projection.execute(publish_ready, (identity,)).fetchone() == (False,)
                    # Wrong operator pin does not alter schema or create the installation receipt.
                    with pytest.raises(psycopg.Error, match="unverified fleet target"):
                        owner.execute(render(activate, uuid4()), prepare=False)
                    owner.execute("ROLLBACK")
                    owner.execute(render(activate, identity), prepare=False)
                    assert pull.execute(public, (identity,)).fetchone() == (True,)
                    assert pull.execute(public, (uuid4(),)).fetchone() == (False,)
                    assert projection.execute(publish_ready, (identity,)).fetchone() == (True,)
                    # A partial deployment must fail closed without leaking an
                    # undefined-function database error through scoped operations.
                    owner.execute(
                        "ALTER FUNCTION hookstride_data.polling_transport_schema_ready() "
                        "RENAME TO polling_transport_schema_ready_fixture",
                    )
                    try:
                        assert pull.execute(public, (identity,)).fetchone() == (False,)
                        assert projection.execute(publish_ready, (identity,)).fetchone() == (False,)
                        with pytest.raises(psycopg.errors.InsufficientPrivilege):
                            manager.execute(
                                "SELECT hookstride_data.polling_control_inventory(%s,%s)",
                                (uuid4(), uuid4()),
                            )
                    finally:
                        owner.execute(
                            "ALTER FUNCTION hookstride_data."
                            "polling_transport_schema_ready_fixture() "
                            "RENAME TO polling_transport_schema_ready",
                        )
                    with pytest.raises(psycopg.errors.InsufficientPrivilege):
                        manager.execute(public, (identity,))
                    with pytest.raises(psycopg.errors.InsufficientPrivilege):
                        pull.execute("SELECT * FROM hookstride_data.events")
                    owner.execute("DELETE FROM hookstride_data.polling_transport_install_receipt")
                    assert pull.execute(public, (identity,)).fetchone() == (False,)
                    assert projection.execute(publish_ready, (identity,)).fetchone() == (False,)
                    owner.execute(render(activate, identity), prepare=False)
                    owner.execute(
                        "UPDATE hookstride_data.polling_transport_install_receipt "
                        "SET retention_digest=decode(repeat('00',32),'hex')",
                    )
                    assert pull.execute(public, (identity,)).fetchone() == (False,)
                    owner.execute(render(activate, identity), prepare=False)
                    owner.execute(
                        "ALTER TABLE hookstride_data.delivery_outbox "
                        "DISABLE TRIGGER http_outbox_transport_guard",
                    )
                    assert pull.execute(public, (identity,)).fetchone() == (False,)
                    owner.execute(
                        "ALTER TABLE hookstride_data.delivery_outbox "
                        "ENABLE TRIGGER http_outbox_transport_guard",
                    )
                    owner.execute(
                        "GRANT SELECT(position) ON hookstride_data.polling_items "
                        "TO hookstride_go_fleet_publisher",
                    )
                    assert projection.execute(publish_ready, (identity,)).fetchone() == (False,)
                    owner.execute(
                        "REVOKE SELECT(position) ON hookstride_data.polling_items "
                        "FROM hookstride_go_fleet_publisher",
                    )

                    suffix = uuid4().hex[:10]
                    account = Account.objects.create(name="Verified", slug=f"poll-prod-{suffix}")
                    project = Project.objects.create(
                        account=account, name="Pull", slug=f"pull-{suffix}",
                    )
                    args = dict(
                        workspace_id=account.pk, expected_target_id=identity, worker_login=worker,
                        legacy_login=legacy, publisher_login=publisher, delivery_key=b"d" * 32,
                        inbound_key=b"i" * 32, polling_publisher=projection,
                    )
                    assert commission_workspace(owner, **args) == "activated"
                    project.refresh_from_db()
                    capability = "SELECT hookstride_data.polling_project_capability(%s,%s,%s,%s)"
                    assert manager.execute(capability, (
                        identity, account.pk, project.pk, project.django_admission_epoch,
                    )).fetchone() == (1,)
                    assert manager.execute(capability, (
                        identity, uuid4(), project.pk, project.django_admission_epoch,
                    )).fetchone() == (0,)
                    endpoint = Endpoint.objects.create(
                        project=project, name="Production pull", url="", transport="polling",
                        auto_replay_epoch=None, auto_replay_preference=False,
                    )
                    assert commission_workspace(owner, **args) == "refreshed"
                    inventory = manager.execute(
                        "SELECT hookstride_data.polling_control_inventory(%s,%s)",
                        (project.pk, endpoint.pk),
                    ).fetchone()[0]
                    assert inventory["groups"][0]["name"] == "default"
                    assert owner.execute(
                        "SELECT count(*) FROM hookstride_data.destination_delivery "
                        "WHERE project_id=%s AND destination_id=%s",
                        (project.pk, endpoint.pk),
                    ).fetchone() == (0,)
                    owner.execute(
                        "UPDATE hookstride_data.polling_runtime_receipts SET "
                        "expires_at=clock_timestamp() WHERE target_id=%s",
                        (identity,),
                    )
                    assert pull.execute(public, (identity,)).fetchone() == (False,)
                    assert manager.execute(capability, (
                        identity, account.pk, project.pk, project.django_admission_epoch,
                    )).fetchone() == (0,)
        finally:
            admin.execute("DROP DATABASE hookstride WITH (FORCE)")
            for name in reversed(created):
                admin.execute(sql.SQL("DROP ROLE {}").format(sql.Identifier(name)))
