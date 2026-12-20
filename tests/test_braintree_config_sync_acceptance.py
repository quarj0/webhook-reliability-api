"""Offline, opt-in regression for the real two-database Braintree publisher."""

import base64
import json
import os
import subprocess
from io import StringIO
from pathlib import Path
from urllib.parse import urlsplit
from uuid import uuid4

import psycopg
import pytest
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from django.core.management import call_command
from django.db import connection
from psycopg import sql

from apps.ingress.models import IncomingSource
from apps.webhooks.models import Account, Endpoint, Project

pytestmark = [
    pytest.mark.django_db(transaction=True),
    pytest.mark.skipif(
        os.environ.get("HOOKSTRIDE_BRAINTREE_CONFIG_SYNC_FIXTURE") != "1",
        reason="Requires explicitly enabled disposable PostgreSQL fixture databases",
    ),
]

ROOT = Path(__file__).resolve().parents[1]
ROLES = ("braintree_fixture_worker", "braintree_fixture_legacy", "braintree_fixture_publisher")
GUARDS = (
    "paid_pending_publisher_draft.sql",
    "delivery_claim_authority_draft.sql",
    "delivery_retention_authority.sql",
)
DELIVERY_KEY = bytes([37]) * 32
INBOUND_KEY = bytes([38]) * 32
RECEIVER = "https://receiver.example.test/hooks"


def _initialize_disposable_go_db(dsn, binary):
    with psycopg.connect(dsn) as database:
        assert database.info.dbname == "hookstride_data_plane_test"
        assert database.execute("SELECT to_regnamespace('hookstride_data') IS NULL").fetchone() == (
            True,
        )
    subprocess.run(
        [str(binary), "init-schema"],
        env={**os.environ, "HOOKSTRIDE_DATA_PLANE_DATABASE_URL": dsn},
        check=True,
        timeout=20,
    )
    with psycopg.connect(dsn) as database:
        assert database.execute("SELECT count(*) FROM hookstride_data.projects").fetchone() == (0,)
        for name in GUARDS:
            database.execute((ROOT / "dataplane" / name).read_text())
        # Fixture-only compatible worker metadata, as in the existing fleet
        # commissioning integration test. No worker runs or relays traffic.
        for role in ROLES:
            database.execute(sql.SQL("CREATE ROLE {} LOGIN").format(sql.Identifier(role)))
        database.execute(
            "GRANT EXECUTE ON FUNCTION hookstride_data.prune_commissioned_history(uuid) "
            "TO braintree_fixture_worker"
        )
        database.execute(
            "INSERT INTO hookstride_data.compatible_delivery_logins "
            "VALUES ('braintree_fixture_worker'::regrole::oid)"
        )
        return database.execute(
            "SELECT id FROM hookstride_data.workspace_escrow_authority WHERE singleton"
        ).fetchone()[0]


def test_config_sync_commissions_then_publishes_and_prunes_private_binding(monkeypatch):
    dsn = os.environ["HOOKSTRIDE_DATA_PLANE_TEST_DATABASE_URL"]
    binary = Path(os.environ["HOOKSTRIDE_DATA_PLANE_TEST_BINARY"]).resolve(strict=True)
    url = urlsplit(dsn)
    assert (url.scheme, url.hostname, url.path, url.query, url.fragment) == (
        "postgresql",
        "127.0.0.1",
        "/hookstride_data_plane_test",
        "sslmode=disable",
        "",
    )
    assert url.port and url.username == "postgres" and url.password == "disposable-fixture-only"
    assert connection.vendor == "postgresql"
    assert connection.settings_dict["NAME"] == "test_hookstride_braintree_django_fixture"
    assert connection.settings_dict["HOST"] == "127.0.0.1"
    assert int(connection.settings_dict["PORT"]) != url.port
    assert not Project.objects.exists()
    for name in ("HOOKSTRIDE_BRAINTREE_SYNC_MODE", "HOOKSTRIDE_DATA_PLANE_SYNC_DATABASE_PASSWORD"):
        monkeypatch.delenv(name, raising=False)
    target = _initialize_disposable_go_db(dsn, binary)
    monkeypatch.setenv("HOOKSTRIDE_DATA_PLANE_SYNC_DATABASE_URL", dsn)
    for kind, role in zip(("WORKER", "LEGACY", "PUBLISHER"), ROLES, strict=True):
        monkeypatch.setenv(f"HOOKSTRIDE_GO_FLEET_{kind}_LOGIN", role)
    monkeypatch.setenv("HOOKSTRIDE_GO_DELIVERY_CONFIG_KEY", base64.b64encode(DELIVERY_KEY).decode())
    monkeypatch.setenv("HOOKSTRIDE_GO_INBOUND_CONFIG_KEY", base64.b64encode(INBOUND_KEY).decode())

    workspace = Account.objects.create(name="Offline Braintree", slug="braintree-fixture")
    project = Project.objects.create(
        name="Offline Braintree",
        slug="braintree-fixture",
        account=workspace,
        monthly_event_quota=10,
    )
    # The real projection validates the HTTPS receiver and encrypts its signing
    # key normally. The reserved synthetic domain is never contacted.
    destination = Endpoint.objects.create(project=project, name="Fixture receiver", url=RECEIVER)
    source = uuid4()

    call_command("commission_go_fleet", check=True, expected_target_id=target, stdout=StringIO())
    call_command("prepare_go_fleet", apply=True, expected_target_id=target, stdout=StringIO())

    def refresh(*, activated=0, refreshed=0):
        stdout = StringIO()
        call_command("commission_go_fleet", apply=True, expected_target_id=target, stdout=stdout)
        assert stdout.getvalue().strip() == str(
            {
                "activated": activated,
                "draining": 0,
                "refreshed": refreshed,
                "blocked": 0,
            }
        )

    refresh(activated=1)
    with psycopg.connect(dsn) as database:
        activation, handoff = database.execute(
            """SELECT a.activation_id, p.delivery_authority_handoff_epoch
               FROM hookstride_data.managed_inbound_authority a
               JOIN hookstride_data.projects p ON p.id=a.project_id
               JOIN hookstride_data.workspace_intake_projects w ON w.project_id=p.id
               WHERE p.id=%s AND w.workspace_id=%s AND p.active AND p.environment='production'
                 AND p.config_expires_at > clock_timestamp()
                 AND a.prepared_allocation_id IS NULL AND a.expires_at > clock_timestamp()
                 AND (SELECT id FROM hookstride_data.workspace_escrow_authority
                      WHERE singleton)=%s""",
            (project.pk, workspace.pk, target),
        ).fetchone()
        assert database.execute(
            "SELECT count(*) FROM hookstride_data.inbound_source_configs"
        ).fetchone() == (0,)
        assert database.execute(
            """SELECT d.active AND s.expires_at > clock_timestamp()
               FROM hookstride_data.destinations d
               JOIN hookstride_data.destination_delivery s
                 ON d.id=s.destination_id AND d.project_id=s.project_id
               WHERE d.id=%s AND d.project_id=%s""",
            (destination.pk, project.pk),
        ).fetchone() == (True,)
    project.refresh_from_db()
    assert project.django_admission_epoch == handoff
    assert len({target, workspace.pk, project.pk, source, activation, destination.pk}) == 6
    monkeypatch.setenv("HOOKSTRIDE_BRAINTREE_SYNC_MODE", "sandbox-only")
    for name, value in {
        "TARGET": target,
        "WORKSPACE": workspace.pk,
        "PROJECT": project.pk,
        "SOURCE": source,
        "ACTIVATION": activation,
        "DESTINATION": destination.pk,
    }.items():
        monkeypatch.setenv(f"HOOKSTRIDE_BRAINTREE_{name}_ID", str(value))
    refresh(refreshed=1)

    with psycopg.connect(dsn) as database:
        row = database.execute(
            "SELECT id, project_id, config FROM hookstride_data.inbound_source_configs"
        ).fetchall()
        [(stored_source, stored_project, encrypted)] = row
        assert (stored_source, stored_project) == (source, project.pk)
        aad = f"hookstride:go-inbound:v1:{project.pk}:{source}".encode()
        assert json.loads(AESGCM(INBOUND_KEY).decrypt(encrypted[:12], encrypted[12:], aad)) == {
            "id": str(source),
            "project": str(project.pk),
            "provider": "braintree",
            "braintree_workspace": str(workspace.pk),
            "braintree_activation": str(activation),
            "routes": [{"event_pattern": "*", "destination": str(destination.pk)}],
        }
    assert not IncomingSource.objects.exists()

    monkeypatch.setenv("HOOKSTRIDE_BRAINTREE_ACTIVATION_ID", str(uuid4()))
    refresh(refreshed=1)
    with psycopg.connect(dsn) as database:
        assert database.execute(
            "SELECT count(*) FROM hookstride_data.inbound_source_configs"
        ).fetchone() == (0,)
        assert database.execute(
            "SELECT activation_id FROM hookstride_data.managed_inbound_authority "
            "WHERE project_id=%s",
            (project.pk,),
        ).fetchone() == (activation,)
        assert database.execute(
            "SELECT active FROM hookstride_data.destinations WHERE id=%s AND project_id=%s",
            (destination.pk, project.pk),
        ).fetchone() == (True,)
        assert database.execute("SELECT count(*) FROM hookstride_data.events").fetchone() == (0,)
    assert not IncomingSource.objects.exists()
