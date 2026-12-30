"""Exercise an isolated branch history on PostgreSQL before joining it.

This script is deliberately only called by the disposable CI service.
It does not connect to or mutate any deployment database.
"""

import os
import uuid

from django.db import IntegrityError, connection, transaction
from django.db.migrations.executor import MigrationExecutor
from django.db.migrations.recorder import MigrationRecorder

APP = "ingress"
MAIN = (APP, "0011_merge_native_setup_and_production_routes")
DEV = (APP, "0019_testing_source_default_forwarding")
FINAL = (APP, "0020_join_source_defaults_and_legacy_histories")


def fail_constraint(callback):
    try:
        with transaction.atomic():
            callback()
    except IntegrityError:
        return
    raise AssertionError("Expected reviewed scope or selector constraint to reject the row")


def fixture(apps, name):
    account = apps.get_model("webhooks", "Account").objects.create(
        name=name, slug=name,
    )
    project = apps.get_model("webhooks", "Project").objects.create(
        account=account, name=name, slug=name,
    )
    endpoint = apps.get_model("webhooks", "Endpoint").objects.create(
        project=project, name=name, url="https://fixture.invalid/receiver",
    )
    source = apps.get_model(APP, "IncomingSource").objects.create(
        project=project, provider="custom", routing="rules",
        name=name, signing_secret="synthetic-fixture-never-a-real-secret",
    )
    return account, project, endpoint, source


def run():
    history = os.environ["INGRESS_CI_HISTORY"]
    assert history in {"main", "dev"}
    connection.ensure_connection()
    assert connection.vendor == "postgresql" and connection.pg_version == 180007
    assert connection.settings_dict["HOST"] == "127.0.0.1"
    assert connection.settings_dict["PORT"] == 55432 or connection.settings_dict["PORT"] == "55432"
    assert connection.settings_dict["NAME"] == f"hookstride_ingress_{history}"
    executor = MigrationExecutor(connection)
    assert not MigrationRecorder(connection).has_table()
    leafs = executor.loader.graph.leaf_nodes()
    assert [leaf for leaf in leafs if leaf[0] == APP] == [FINAL]
    initial = [leaf for leaf in leafs if leaf[0] != APP] + [MAIN if history == "main" else DEV]
    executor.migrate(initial)
    old = executor.loader.project_state(initial).apps
    account, project, endpoint, source = fixture(old, f"fixture-{history}")
    route_model = old.get_model(APP, "EventRoute")
    options = {"is_source_default": True} if history == "dev" else {}
    row = route_model.objects.create(
        source_id=source.pk, endpoint_id=endpoint.pk, event_pattern="*", **options,
    )
    applied = MigrationRecorder(connection).applied_migrations()
    assert FINAL not in applied
    if history == "main":
        assert MAIN in applied and DEV not in applied
    else:
        assert DEV in applied and MAIN not in applied
        assert (APP, "0018_source_default_forwarding") in applied

    executor = MigrationExecutor(connection)
    executor.migrate(leafs)
    new = executor.loader.project_state(leafs).apps
    Route = new.get_model(APP, "EventRoute")
    projected = Route.objects.get(pk=row.pk)
    assert projected.source_id == source.pk and projected.endpoint_id == endpoint.pk
    assert projected.is_source_default is (history == "dev")
    assert projected.event_pattern == "*"
    applied = MigrationRecorder(connection).applied_migrations()
    assert {MAIN, DEV, FINAL} <= set(applied)

    # A process still using its old main ORM may insert an ordinary explicit route.
    if history == "main":
        old_route = route_model.objects.create(
            source_id=source.pk, endpoint_id=endpoint.pk, event_pattern="old.client.*",
        )
        assert Route.objects.get(pk=old_route.pk).is_source_default is False
        projected.is_source_default = True
        projected.save(update_fields=["is_source_default"])
    Endpoint = new.get_model("webhooks", "Endpoint")
    second_endpoint = Endpoint.objects.create(
        project_id=project.pk, name="Second", url="https://fixture.invalid/second",
    )
    fail_constraint(lambda: Route.objects.create(
        source_id=source.pk, endpoint_id=second_endpoint.pk,
        event_pattern="*", is_source_default=True,
    ))
    fail_constraint(lambda: Route.objects.filter(pk=projected.pk).update(event_pattern="filtered"))

    # Testing identity and source/destination scope are separate from Production.
    TP = new.get_model(APP, "TestingWorkspaceProject")
    TS = new.get_model(APP, "TestingWorkspaceSource")
    TD = new.get_model(APP, "TestingWorkspaceDestination")
    TR = new.get_model(APP, "TestingWorkspaceRoute")
    testing = TP.objects.create(account_id=account.pk, name="Testing")
    sibling = TP.objects.create(account_id=account.pk, name="Other Testing")
    ts = TS.objects.create(project=testing, name="Source", provider="custom")
    td = TD.objects.create(
        project=testing, name="Destination", url="https://fixture.invalid/test",
        signing_ciphertext="synthetic",
    )
    wrong = TD.objects.create(
        project=sibling, name="Foreign", url="https://fixture.invalid/foreign",
        signing_ciphertext="synthetic",
    )
    tr = TR.objects.create(project=testing, source=ts, destination=td, is_source_default=True)
    fail_constraint(lambda: TR.objects.create(
        project=testing, source=ts, destination=wrong, is_source_default=False,
    ))
    fail_constraint(lambda: TR.objects.filter(pk=tr.pk).update(payload_format="raw"))
    fail_constraint(lambda: TR.objects.create(
        project=testing, source=ts, destination=td, is_source_default=True,
    ))
    assert not Route.objects.filter(source_id=ts.pk).exists()
    assert uuid.UUID(str(project.pk)) != testing.pk

    # Old ORM deletes with no newly introduced Testing rows still work.
    OldAccount = old.get_model("webhooks", "Account")
    spare = OldAccount.objects.create(name="Old empty", slug="old-empty")
    spare_id = spare.pk
    spare.delete()
    assert not new.get_model("webhooks", "Account").objects.filter(pk=spare_id).exists()
    OldSource = old.get_model(APP, "IncomingSource")
    legacy_source = OldSource.objects.create(
        project_id=project.pk, provider="custom", routing="rules", name="Old delete",
        signing_secret="synthetic-fixture",
    )
    legacy_route = route_model.objects.create(
        source_id=legacy_source.pk, endpoint_id=endpoint.pk, event_pattern="legacy.delete",
    )
    legacy_route_id = legacy_route.pk
    legacy_source.delete()
    assert not Route.objects.filter(pk=legacy_route_id).exists()
    assert Route.objects.filter(pk=projected.pk).exists() and TR.objects.filter(pk=tr.pk).exists()

    # New Testing rows cannot be erased by a stale writer which knows nothing
    # about the required FK. The new ORM must cascade within the exact account.
    # Before opening Testing writes, the release must retire that old writer.
    Account = new.get_model("webhooks", "Account")
    other_account = Account.objects.create(name="Cascade", slug="cascade")
    only_testing = TP.objects.create(account=other_account, name="Only Testing")
    other_source = TS.objects.create(project=only_testing, name="Other", provider="custom")
    other_dest = TD.objects.create(
        project=only_testing, name="Other", url="https://fixture.invalid/other",
        signing_ciphertext="synthetic",
    )
    other_route = TR.objects.create(
        project=only_testing, source=other_source, destination=other_dest,
    )
    if history == "main":
        fail_constraint(lambda: OldAccount.objects.get(pk=other_account.pk).delete())
        assert Account.objects.filter(pk=other_account.pk).exists()
        assert TR.objects.filter(pk=other_route.pk).exists()
    other_account_id, only_testing_id, other_route_id = (
        other_account.pk, only_testing.pk, other_route.pk,
    )
    other_account.delete()
    assert not Account.objects.filter(pk=other_account_id).exists()
    assert not TP.objects.filter(pk=only_testing_id).exists()
    assert not TR.objects.filter(pk=other_route_id).exists()
    assert TP.objects.filter(pk=testing.pk).exists() and TR.objects.filter(pk=tr.pk).exists()
    assert Route.objects.filter(pk=projected.pk).exists()

    # Explicitly select the source-default branch, not its sibling join. A
    # no-op rollback of an unrelated merge leaf proves nothing about guards.
    assert TR.objects.filter(pk=tr.pk, is_source_default=True).exists()
    assert Route.objects.filter(pk=projected.pk, is_source_default=True).exists()
    executor = MigrationExecutor(connection)
    revert = [(APP, "0018_source_default_forwarding")]
    plan = executor.migration_plan(revert)
    planned = {(migration.app_label, migration.name, backwards) for migration, backwards in plan}
    assert (APP, "0019_testing_source_default_forwarding", True) in planned, planned
    try:
        executor.migrate(revert, plan=plan)
    except RuntimeError as exc:
        assert "source-default" in str(exc).lower() or "source default" in str(exc).lower()
    else:
        raise AssertionError("Unsafe Testing rollback unexpectedly succeeded")
    assert TR.objects.filter(pk=tr.pk, is_source_default=True).exists()
    assert Route.objects.filter(pk=projected.pk, is_source_default=True).exists()

    # Exercise the Production guard separately after intentionally clearing
    # the synthetic Testing classification. This is disposable data only.
    TR.objects.filter(is_source_default=True).update(is_source_default=False)
    executor = MigrationExecutor(connection)
    revert = [(APP, "0017_testing_metadata_recovery")]
    plan = executor.migration_plan(revert)
    planned = {(migration.app_label, migration.name, backwards) for migration, backwards in plan}
    assert (APP, "0018_source_default_forwarding", True) in planned, planned
    try:
        executor.migrate(revert, plan=plan)
    except RuntimeError as exc:
        assert "source-default" in str(exc).lower() or "source default" in str(exc).lower()
    else:
        raise AssertionError("Unsafe Production rollback unexpectedly succeeded")
    assert Route.objects.filter(pk=projected.pk, is_source_default=True).exists()
    print(
        f"PASS: {history} branch history; preserved route/default classification, "
        "old ORM overlap, scope constraints and guarded rollback"
    )


run()
