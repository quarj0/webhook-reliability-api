"""GitHub-hosted fixture only: seed/check the private mounted Braintree stack."""

import os
import sys
from pathlib import Path
from urllib.parse import urlsplit
from uuid import UUID, uuid4

import django
import psycopg
from psycopg import sql

ROLES = ("braintree_fixture_worker", "braintree_fixture_legacy", "braintree_fixture_publisher")
GUARDS = (
    "paid_pending_publisher_draft.sql",
    "delivery_claim_authority_draft.sql",
    "delivery_retention_authority.sql",
)
SYNC = "HOOKSTRIDE_DATA_PLANE_SYNC_DATABASE_URL"


def connect_fixture():
    if os.getenv("HOOKSTRIDE_BRAINTREE_MOUNTED_FIXTURE") != "github-disposable":
        raise SystemExit("Not a disposable mounted fixture")
    go = urlsplit(os.environ[SYNC])
    control = urlsplit(os.environ["DATABASE_URL"])
    if (
        (go.scheme, go.hostname, go.path, go.query, go.username)
        != ("postgresql", "postgres", "/hookstride_go_staging", "sslmode=disable", "hookstride_go")
        or (control.scheme, control.hostname, control.path, control.query, control.username)
        != (
            "postgresql", "django-fixture", "/hookstride_braintree_fixture",
            "sslmode=verify-full&sslrootcert=/app/fixture-ca.crt&gssencmode=disable", "fixture",
        )
        or go.port != 5432
        or control.port != 5432
        or go.fragment
        or control.fragment
        or go.password
        or control.password != "disposable-fixture-only"
    ):
        raise SystemExit("Unexpected fixture database identity")
    return psycopg.connect(
        os.environ[SYNC], password=os.environ["HOOKSTRIDE_DATA_PLANE_SYNC_DATABASE_PASSWORD"],
    )


def seed():
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
    django.setup()
    from django.core.management import call_command

    from apps.webhooks.models import Account, Endpoint, Project

    with connect_fixture() as connection:
        result = connection.execute("SELECT count(*) FROM hookstride_data.projects").fetchone()
        assert result == (0,)
        for name in GUARDS:
            connection.execute((Path("/fixture-sql") / name).read_text())
        for role in ROLES:
            connection.execute(sql.SQL("CREATE ROLE {} LOGIN").format(sql.Identifier(role)))
        connection.execute(
            "GRANT EXECUTE ON FUNCTION hookstride_data.prune_commissioned_history(uuid) "
            "TO braintree_fixture_worker"
        )
        connection.execute(
            "INSERT INTO hookstride_data.compatible_delivery_logins "
            "VALUES ('braintree_fixture_worker'::regrole::oid)"
        )
        target, = connection.execute(
            "SELECT id FROM hookstride_data.workspace_escrow_authority WHERE singleton"
        ).fetchone()

    os.environ.pop("HOOKSTRIDE_BRAINTREE_SYNC_MODE", None)
    os.environ["HOOKSTRIDE_GO_FLEET_TARGET_ID"] = str(target)
    for kind, role in zip(("WORKER", "LEGACY", "PUBLISHER"), ROLES, strict=True):
        os.environ[f"HOOKSTRIDE_GO_FLEET_{kind}_LOGIN"] = role

    from django.db import connection
    assert connection.settings_dict["NAME"] == "hookstride_braintree_fixture"
    connection.ensure_connection()
    assert connection.connection.pgconn.ssl_in_use
    call_command("migrate", interactive=False, verbosity=0, stdout=sys.stderr)
    assert not Project.objects.exists()
    workspace = Account.objects.create(name="Offline Braintree", slug="braintree-mounted-fixture")
    project = Project.objects.create(
        name="Offline Braintree", slug="braintree-mounted-fixture", account=workspace,
        monthly_event_quota=10,
    )
    destination = Endpoint.objects.create(
        project=project,
        name="Undeliverable private fixture",
        url="https://receiver.example.test/hooks",
    )
    call_command("commission_go_fleet", check=True, expected_target_id=target, stdout=sys.stderr)
    call_command("prepare_go_fleet", apply=True, expected_target_id=target, stdout=sys.stderr)
    call_command("commission_go_fleet", apply=True, expected_target_id=target, stdout=sys.stderr)

    with connect_fixture() as connection:
        activation, = connection.execute(
            "SELECT activation_id FROM hookstride_data.managed_inbound_authority "
            "WHERE project_id=%s AND prepared_allocation_id IS NULL "
            "AND expires_at > clock_timestamp()", (project.pk,),
        ).fetchone()
    scope = dict(
        TARGET_ID=target, WORKSPACE_ID=workspace.pk, PROJECT_ID=project.pk,
        SOURCE_ID=uuid4(), ACTIVATION_ID=activation, DESTINATION_ID=destination.pk,
    )
    assert len(set(scope.values())) == 6
    for name, value in scope.items():
        os.environ[f"HOOKSTRIDE_BRAINTREE_{name}"] = str(value)
    os.environ["HOOKSTRIDE_BRAINTREE_SYNC_MODE"] = "sandbox-only"
    call_command("commission_go_fleet", apply=True, expected_target_id=target, stdout=sys.stderr)
    with connect_fixture() as connection:
        assert connection.execute(
            "SELECT id, project_id FROM hookstride_data.inbound_source_configs"
        ).fetchall() == [(scope["SOURCE_ID"], project.pk)]
    for name, value in scope.items():
        print(f"HOOKSTRIDE_BRAINTREE_{name}={value}")


def check(expected):
    project = UUID(os.environ["HOOKSTRIDE_BRAINTREE_PROJECT_ID"])
    workspace = UUID(os.environ["HOOKSTRIDE_BRAINTREE_WORKSPACE_ID"])
    source = UUID(os.environ["HOOKSTRIDE_BRAINTREE_SOURCE_ID"])
    destination = UUID(os.environ["HOOKSTRIDE_BRAINTREE_DESTINATION_ID"])
    with connect_fixture() as connection:
        actual = connection.execute(
            """
            SELECT
                (SELECT count(*) FROM hookstride_data.inbound_receipts
                   WHERE project_id=%s AND source_id=%s),
                (SELECT count(*) FROM hookstride_data.events WHERE project_id=%s),
                (SELECT coalesce(sum(consumed),0) FROM hookstride_data.workspace_intake_grants
                   WHERE workspace_id=%s),
                (SELECT count(*) FROM hookstride_data.delivery_outbox
                   WHERE scope_project=%s AND scope_destination=%s),
                (SELECT count(*) FROM hookstride_data.delivery_attempts)
            """, (project, source, project, workspace, project, destination),
        ).fetchone()
    assert actual == (expected, expected, expected, expected, 0), actual
    print(f"Private fixture receipt/event/debit/queued={expected}; attempts=0.")


if __name__ == "__main__":
    command, = sys.argv[1:]
    if command == "seed":
        seed()
    elif command in ("before", "after"):
        check(0 if command == "before" else 1)
    else:
        raise SystemExit("Unknown fixture operation")
