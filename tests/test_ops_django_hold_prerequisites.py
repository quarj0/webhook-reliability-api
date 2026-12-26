"""Disposable PG-only additive migration and scope-fence proof; no Ops actions."""

from concurrent.futures import ThreadPoolExecutor
from threading import Event as ThreadEvent
from time import monotonic, sleep

import pytest
from django.db import IntegrityError, close_old_connections, connection, connections, transaction
from django.db.migrations.executor import MigrationExecutor

from apps.webhooks.models import Account, DjangoDeliveryHold, Endpoint, Project

OLD = [("webhooks", "0026_scoped_project_resource_keys")]
NEW = [("webhooks", "0027_ops_django_hold_prerequisites")]


def require_disposable_postgres():
    if connection.vendor != "postgresql":
        pytest.skip("Requires the PostgreSQL activation and advisory-lock guards.")
    assert connection.settings_dict["NAME"].startswith("test_")
    assert connection.settings_dict["HOST"] in {"localhost", "127.0.0.1"}


@pytest.mark.django_db(transaction=True)
def test_additive_hold_schema_upgrade_old_binary_write_and_reversible_empty_rollback():
    require_disposable_postgres()
    executor = MigrationExecutor(connection)
    executor.migrate(OLD)
    try:
        old = executor.loader.project_state(OLD).apps
        legacy_account = old.get_model("webhooks", "Account")
        account = legacy_account.objects.create(slug="prior-account", name="Prior", is_active=False)
        legacy_project = old.get_model("webhooks", "Project")
        project = legacy_project.objects.create(account=account, slug="prior", name="Prior")
        MigrationExecutor(connection).migrate(NEW)
        upgraded = Account.objects.get(pk=account.pk)
        assert upgraded.activation_revision == 0 and not upgraded.is_active
        assert Project.objects.filter(pk=project.pk, account_id=account.pk).exists()
        # The old binary omits the newly introduced column; the DB default persists.
        new_from_old = legacy_account.objects.create(slug="old-writer", name="Old writer")
        assert Account.objects.get(pk=new_from_old.pk).activation_revision == 0
        Account.objects.filter(pk=account.pk).update(is_active=False)
        upgraded.refresh_from_db()
        assert upgraded.activation_revision == 1 and not upgraded.is_active
        Account.objects.filter(pk=account.pk).update(name="Changed")
        upgraded.refresh_from_db()
        assert upgraded.activation_revision == 1
        Account.objects.filter(pk=account.pk).update(activation_revision=99)
        upgraded.refresh_from_db()
        assert upgraded.activation_revision == 2  # Caller cannot reset or jump revision.
        assert not DjangoDeliveryHold.objects.exists()
        hold = DjangoDeliveryHold.objects.create(workspace_id=account.pk)
        with pytest.raises(RuntimeError, match="while Ops delivery holds exist"):
            MigrationExecutor(connection).migrate(OLD)
        assert DjangoDeliveryHold.objects.filter(pk=hold.pk).exists()
        hold.delete()  # Synthetic fixture only, not an actual Ops release path.
        # Empty rollback never alters existing data.
        MigrationExecutor(connection).migrate(OLD)
        assert legacy_account.objects.get(pk=account.pk).name == "Changed"
        assert not legacy_account.objects.get(pk=account.pk).is_active
        assert legacy_account.objects.filter(pk=new_from_old.pk).exists()
        assert legacy_project.objects.filter(pk=project.pk).exists()
        with connection.cursor() as cursor:
            cursor.execute("SELECT to_regclass('webhooks_djangodeliveryhold')")
            assert cursor.fetchone()[0] is None
            cursor.execute("SELECT to_regprocedure('hookstride_account_activation_revision()')")
            assert cursor.fetchone()[0] is None
            cursor.execute("SELECT to_regprocedure('hookstride_django_hold_publication()')")
            assert cursor.fetchone()[0] is None
    finally:
        MigrationExecutor(connection).migrate(NEW)


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("scope_kind", ["workspace", "endpoint"])
def test_schema_publication_fence_blocks_shared_scope_until_commit(scope_kind):
    require_disposable_postgres()
    account = Account.objects.create(name="Scope", slug="scope")
    project = Project.objects.create(account=account, name="Scope", slug="scope")
    endpoint = Endpoint.objects.create(project=project, name="Test", url="https://example.test")
    fields = {"workspace": account} if scope_kind == "workspace" else {"endpoint": endpoint}
    key = account.pk if scope_kind == "workspace" else endpoint.pk
    with pytest.raises(IntegrityError), transaction.atomic():
        DjangoDeliveryHold.objects.create()
    with pytest.raises(IntegrityError), transaction.atomic():
        DjangoDeliveryHold.objects.create(workspace=account, endpoint=endpoint)
    entered = ThreadEvent()
    worker_pid = []

    def read_after_fence():
        close_old_connections()
        try:
            connection.ensure_connection()
            worker_pid.append(connection.connection.info.backend_pid)
            with transaction.atomic(), connection.cursor() as cursor:
                entered.set()
                cursor.execute(
                    "SELECT pg_advisory_xact_lock_shared(hashtextextended(%s, 0))",
                    [f"hookstride:django-delivery-hold:{scope_kind}:{key}"],
                )
                return DjangoDeliveryHold.objects.filter(**fields).exists()
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=1) as executor:
        with transaction.atomic():
            DjangoDeliveryHold.objects.create(**fields)
            pending = executor.submit(read_after_fence)
            assert entered.wait(5), "thread did not begin scope read"
            deadline = monotonic() + 5
            with connection.cursor() as cursor:
                while True:
                    cursor.execute(
                        "SELECT EXISTS (SELECT 1 FROM pg_locks "
                        "WHERE pid=%s AND locktype='advisory' AND NOT granted)",
                        worker_pid,
                    )
                    if cursor.fetchone()[0]:
                        break
                    assert not pending.done(), "reader crossed uncommitted hold"
                    assert monotonic() < deadline, "reader did not wait for publication"
                    sleep(0.01)
        assert pending.result(timeout=5)
    with pytest.raises(IntegrityError), transaction.atomic():
        DjangoDeliveryHold.objects.create(**fields)
    # No active state or delivery behavior has been changed by this schema proof.
    account.refresh_from_db()
    endpoint.refresh_from_db()
    assert account.is_active and endpoint.is_active


@pytest.mark.django_db(transaction=True)
def test_schema_rollback_waits_for_concurrent_hold_then_refuses_removal():
    require_disposable_postgres()
    account = Account.objects.create(name="Concurrent", slug="concurrent")
    entered = ThreadEvent()
    worker_pid = []

    def reverse():
        close_old_connections()
        try:
            connection.ensure_connection()
            worker_pid.append(connection.connection.info.backend_pid)
            entered.set()
            with pytest.raises(RuntimeError, match="while Ops delivery holds exist"):
                MigrationExecutor(connection).migrate(OLD)
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=1) as executor:
        with transaction.atomic():
            hold = DjangoDeliveryHold.objects.create(workspace=account)
            pending = executor.submit(reverse)
            assert entered.wait(5)
            deadline = monotonic() + 5
            with connection.cursor() as cursor:
                while True:
                    cursor.execute(
                        "SELECT EXISTS (SELECT 1 FROM pg_locks WHERE pid=%s "
                        "AND relation='webhooks_djangodeliveryhold'::regclass "
                        "AND mode='AccessExclusiveLock' AND NOT granted)",
                        worker_pid,
                    )
                    if cursor.fetchone()[0]:
                        break
                    assert not pending.done(), "rollback crossed the uncommitted hold"
                    assert monotonic() < deadline, "rollback did not wait for hold publication"
                    sleep(0.01)
        pending.result(timeout=5)
    assert DjangoDeliveryHold.objects.filter(pk=hold.pk).exists()
    hold.delete()  # Disposable fixture only.
