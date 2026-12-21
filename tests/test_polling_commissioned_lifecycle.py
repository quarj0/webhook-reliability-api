"""Actual Django endpoint creation, fleet publication and restricted poll/ack."""

import hashlib
import os
from datetime import timedelta
from pathlib import Path
from uuid import UUID, uuid4

import psycopg
import pytest
from django.contrib.auth import get_user_model
from django.db import connection
from django.utils import timezone
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo
from psycopg.types.json import Jsonb
from rest_framework.test import APIClient

from apps.controlplane.go_fleet_commission import commission_workspace
from apps.controlplane.models import AccountMembership, ControlToken
from apps.webhooks.models import Account, APIKey, Project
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
    finally:
        admin.close()
        # Only the uniquely created loopback test database and roles are removed.
        with psycopg.connect(dsn, autocommit=True) as cleanup:
            if created_database:
                cleanup.execute(sql.SQL("DROP DATABASE {}").format(sql.Identifier(database)))
            for name in reversed(created_roles):
                cleanup.execute(sql.SQL("DROP ROLE {}").format(sql.Identifier(name)))
