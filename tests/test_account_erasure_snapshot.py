"""Actual pg_dump/pg_restore rehearsal, exclusively on disposable CI stores."""

import os
import re
import subprocess
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit
from uuid import uuid4

import psycopg
import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import connection, connections
from django.utils import timezone

from apps.controlplane.account_erasure_stores import journal_entries
from apps.controlplane.base import User
from apps.controlplane.models import AccountErasure, AccountMembership
from apps.webhooks.models import Account, Project
from tests.test_account_erasure import BROWSER, CONFIRM, request_link, session

DJANGO_DB = "test_hookstride_ci"
GO_DB = "hookstride_erasure_restore_go"
JOURNAL_DB = "hookstride_erasure_restore_journal"


@pytest.mark.django_db(transaction=True)
def test_restore_both_pre_erasure_snapshots(settings):
    container = os.getenv("ERASURE_SNAPSHOT_PG_CONTAINER")
    if not container:
        pytest.skip("Requires the dedicated disposable PostgreSQL snapshot CI job.")
    assert re.fullmatch(r"[0-9a-f]{64}", container)
    assert os.getenv("GITHUB_ACTIONS") == "true"
    source = urlsplit(os.environ["DATABASE_URL"])
    assert (source.hostname, source.username, source.password, source.path) == (
        "127.0.0.1", "ci", "synthetic-erasure-ci-only", "/hookstride_ci",
    )
    # For the self-hosted fixture, prove the port is the actual binding of
    # the disposable container on the private rootless daemon. Preserve
    # the fixed-port guard on the GitHub-hosted service-container lane.
    if os.getenv("DOCKER_HOST"):
        socket = os.environ["DOCKER_HOST"]
        if os.getenv("RUNNER_ENVIRONMENT") == "github-hosted":
            assert socket == "unix:///var/run/docker.sock"
        else:
            assert re.fullmatch(r"unix:///tmp/hsd\.[A-Za-z0-9]+/run/docker\.sock", socket)
            assert socket == f'unix://{os.environ["XDG_RUNTIME_DIR"]}/docker.sock'
        assert source.port is not None and 1 <= source.port <= 65535
        binding = subprocess.check_output(
            ["docker", "-H", socket, "port", container, "5432/tcp"],
            text=True, timeout=10,
        ).strip()
        assert binding == f"127.0.0.1:{source.port}"
    else:
        assert source.port == 5432
    assert connection.vendor == "postgresql"
    assert connection.settings_dict["NAME"] == DJANGO_DB
    assert connection.settings_dict["HOST"] == "127.0.0.1"
    assert connection.settings_dict["USER"] == "ci"
    assert int(connection.settings_dict["PORT"]) == source.port

    def dsn(name):
        assert name in {GO_DB, JOURNAL_DB}
        return urlunsplit(source._replace(path=f"/{name}"))

    def postgres_tool(tool, name, *args, data=None):
        assert name in {DJANGO_DB, GO_DB}
        assert tool in {"pg_dump", "pg_restore"}
        return subprocess.run(
            ["docker", "exec", "-i", container, tool, "-U", "ci", "-d", name, *args],
            input=data, stdout=subprocess.PIPE, check=True, timeout=120,
        ).stdout

    settings.ACCOUNT_ERASURE_ENABLED = True
    settings.HOOKSTRIDE_FRONTEND_ORIGIN = "https://app.example.test"
    settings.ACCOUNT_ERASURE_FINANCIAL_RETENTION_DAYS = 30
    settings.ACCOUNT_ERASURE_JOURNAL_DSN = dsn(JOURNAL_DB)
    settings.ACCOUNT_ERASURE_GO_DATABASE_URL = dsn(GO_DB)
    settings.ACCOUNT_ERASURE_JOURNAL_KEY = "disposable-snapshot-key-" * 3
    journal_id = uuid4()
    settings.ACCOUNT_ERASURE_JOURNAL_ID = str(journal_id)
    with psycopg.connect(dsn(JOURNAL_DB)) as journal:
        journal.execute("CREATE TABLE hookstride_erasure_journal_identity (id uuid PRIMARY KEY)")
        journal.execute(
            "INSERT INTO hookstride_erasure_journal_identity VALUES (%s)", (journal_id,),
        )
    call_command("process_account_erasure", "--init-journal")

    def customer(label):
        user = User.objects.create_user(
            username=f"{label}@example.test", email=f"{label}@example.test",
        )
        account = Account.objects.create(name=label, slug=label)
        AccountMembership.objects.create(user=user, account=account, role="owner")
        project = Project.objects.create(name=label, slug=label, account=account)
        return user.pk, account.pk, project.pk

    deleted = customer("snapshot-erased")
    survivor = customer("snapshot-survivor")
    with psycopg.connect(dsn(GO_DB)) as go:
        for name in ("schema.sql", "delivery_schema.sql", "workspace_budget.sql"):
            go.execute((Path("dataplane") / name).read_text())
        for scope in (deleted, survivor):
            go.execute("INSERT INTO hookstride_data.projects(id) VALUES (%s)", (scope[2],))

    connections.close_all()
    django_snapshot = postgres_tool("pg_dump", DJANGO_DB, "-Fc")
    go_snapshot = postgres_tool("pg_dump", GO_DB, "-Fc")

    client, _ = session(User.objects.get(pk=deleted[0]))
    token = request_link(client)
    assert (
        client.post(CONFIRM, {"browser": BROWSER, "token": token}, format="json").status_code
        == 202
    )
    call_command("process_account_erasure")
    AccountErasure.objects.filter(user_id=deleted[0]).update(purge_after=timezone.now())
    call_command("process_account_erasure")

    def verify_scope(scope, present):
        user_id, account_id, project_id = scope
        assert User.objects.filter(pk=user_id).exists() is present
        assert Account.objects.filter(pk=account_id).exists() is present
        assert Project.objects.filter(pk=project_id).exists() is present
        with psycopg.connect(dsn(GO_DB)) as go:
            assert bool(go.execute(
                "SELECT id FROM hookstride_data.projects WHERE id = %s", (project_id,),
            ).fetchone()) is present

    verify_scope(deleted, False)
    verify_scope(survivor, True)
    entries = list(journal_entries())
    assert len(entries) == 1 and entries[0][0] == deleted[0]

    connections.close_all()
    for name, snapshot in ((DJANGO_DB, django_snapshot), (GO_DB, go_snapshot)):
        postgres_tool("pg_restore", name, "--clean", "--if-exists", "--exit-on-error",
                      "--no-owner", "--no-privileges", data=snapshot)
    verify_scope(deleted, True)
    verify_scope(survivor, True)
    assert list(journal_entries()) == entries

    settings.ACCOUNT_ERASURE_JOURNAL_ID = str(uuid4())
    with pytest.raises(CommandError, match="required store"):
        call_command("process_account_erasure", "--restore-offline")
    verify_scope(deleted, True)
    settings.ACCOUNT_ERASURE_JOURNAL_ID = str(journal_id)
    for _ in range(2):
        call_command("process_account_erasure", "--restore-offline")
        verify_scope(deleted, False)
        verify_scope(survivor, True)
        assert list(journal_entries()) == entries
