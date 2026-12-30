"""Disposable PostgreSQL history and old-runtime overlap proof; never a deployment tool."""

import hashlib
import os
import uuid
from datetime import date
from types import SimpleNamespace

from django.db import IntegrityError, OperationalError, connection, transaction
from django.db.migrations.exceptions import IrreversibleError
from django.db.migrations.executor import MigrationExecutor
from django.db.migrations.recorder import MigrationRecorder
from django.utils import timezone
from rest_framework.exceptions import AuthenticationFailed, PermissionDenied
from rest_framework.test import APIRequestFactory

APP = "webhooks"
MAIN = (APP, "0020_endpoint_transport_foundation")
DEV = (APP, "0026_scoped_project_resource_keys")
FINAL = (APP, "0027_join_legacy_defaults_and_scoped_keys")


def deny_integrity(callback):
    try:
        with transaction.atomic():
            callback()
    except IntegrityError:
        return
    raise AssertionError("Expected the actual PostgreSQL scope/shape guard to reject")


def key_fields(project_id, scopes=None):
    prefix = uuid.uuid4().hex[:16]
    family = "whrk" if scopes is None else "whrks"
    raw = f"{family}_{prefix}_synthetic-fixture-only"
    return raw, {
        "project_id": project_id,
        "name": "Synthetic",
        "prefix": prefix,
        "key_hash": hashlib.sha256(raw.encode()).hexdigest(),
        "last_four": raw[-4:],
        "scopes": scopes,
    }


def dormant_variants(apps, project_id):
    Key = apps.get_model(APP, "APIKey")
    Endpoint = apps.get_model(APP, "Endpoint")
    raw, fields = key_fields(project_id, ["events:read", "usage:read"])
    scoped = Key.objects.create(**fields)
    standard = Endpoint.objects.create(
        project_id=project_id,
        name="Synthetic Standard",
        url="https://fixture.invalid/standard",
        signing_protocol="standard_webhooks",
        standard_signing_secret_ciphertext="synthetic-standard-only",
        signing_secret_ciphertext="",
        signing_secret_legacy="",
    )
    polling = Endpoint.objects.create(
        project_id=project_id,
        name="Synthetic polling",
        url="",
        transport="polling",
        auto_replay_epoch=None,
        auto_replay_preference=False,
    )
    return scoped, raw, standard, polling


def reverse_guard(target, migration_name, exception, message=None):
    executor = MigrationExecutor(connection)
    plan = executor.migration_plan([target])
    planned = {(migration.app_label, migration.name, backwards) for migration, backwards in plan}
    assert (APP, migration_name, True) in planned, planned
    try:
        executor.migrate([target], plan=plan)
    except exception as error:
        if message:
            assert message in str(error), str(error)
    else:
        raise AssertionError(f"Unsafe rollback of {migration_name} unexpectedly succeeded")


def run():
    history = os.environ["WEBHOOK_CI_HISTORY"]
    assert history in {"main", "dev"}
    connection.ensure_connection()
    assert connection.vendor == "postgresql" and connection.pg_version == 180007
    assert connection.settings_dict["HOST"] == "127.0.0.1"
    assert str(connection.settings_dict["PORT"]) == "55432"
    assert connection.settings_dict["NAME"] == f"hookstride_webhooks_{history}"
    assert not MigrationRecorder(connection).has_table()
    executor = MigrationExecutor(connection)
    leafs = executor.loader.graph.leaf_nodes()
    assert [leaf for leaf in leafs if leaf[0] == APP] == [FINAL]
    initial = [leaf for leaf in leafs if leaf[0] != APP] + [MAIN if history == "main" else DEV]
    executor.migrate(initial)
    old = executor.loader.project_state(initial).apps
    OldAccount = old.get_model(APP, "Account")
    OldProject = old.get_model(APP, "Project")
    OldEndpoint = old.get_model(APP, "Endpoint")
    OldKey = old.get_model(APP, "APIKey")
    OldUsage = old.get_model(APP, "UsageMonthly")
    account = OldAccount.objects.create(name=f"Fixture {history}", slug=f"fixture-{history}")
    project = OldProject.objects.create(
        account=account, name="Legacy Django fixture", slug="legacy-django",
    )
    frozen_epoch = uuid.uuid4()
    commissioned = OldProject.objects.create(
        account=account, name="Commissioned fixture", slug="commissioned",
        django_admission_epoch=frozen_epoch,
    )
    sibling = OldProject.objects.create(account=account, name="Other", slug="other")
    legacy_endpoint = OldEndpoint.objects.create(
        project_id=project.pk, name="Legacy receiver", url="https://fixture.invalid/legacy",
        signing_secret_ciphertext="synthetic-legacy-only",
    )
    _, old_fields = key_fields(project.pk)
    legacy_key = OldKey.objects.create(**old_fields)
    usage = OldUsage.objects.create(
        project_id=project.pk, period_start=date(2026, 1, 1),
        events_ingested=7, go_events_ingested=3,
    )
    # Positive Django metering belongs only to its still-unfrozen legacy
    # project. A distinct frozen Go project must continue refusing it.
    try:
        with transaction.atomic():
            OldUsage.objects.create(
                project_id=commissioned.pk, period_start=date(2026, 1, 1), events_ingested=1,
            )
    except OperationalError as error:
        assert getattr(error.__cause__, "sqlstate", None) == "HSF01", str(error)
    else:
        raise AssertionError("Frozen project accepted positive legacy usage")
    before = None
    if history == "dev":
        before = dormant_variants(old, commissioned.pk)
    applied = MigrationRecorder(connection).applied_migrations()
    assert FINAL not in applied
    assert ((DEV in applied) == (history == "dev"))

    executor = MigrationExecutor(connection)
    executor.migrate(leafs)
    new = executor.loader.project_state(leafs).apps
    Key = new.get_model(APP, "APIKey")
    Endpoint = new.get_model(APP, "Endpoint")
    Usage = new.get_model(APP, "UsageMonthly")
    final_endpoint = Endpoint.objects.get(pk=legacy_endpoint.pk)
    assert final_endpoint.transport == "http"
    assert final_endpoint.signing_protocol == "hookstride_hmac"
    assert final_endpoint.signing_secret_ciphertext == "synthetic-legacy-only"
    assert final_endpoint.standard_signing_secret_ciphertext == ""
    assert final_endpoint.auto_replay_trigger == "successful_delivery"
    assert final_endpoint.auto_replay_max_replays == 1
    assert Key.objects.get(pk=legacy_key.pk).scopes is None
    assert Usage.objects.get(pk=usage.pk).go_events_ingested == 3
    assert new.get_model(APP, "Project").objects.get(
        pk=commissioned.pk,
    ).django_admission_epoch == frozen_epoch
    try:
        with transaction.atomic():
            Usage.objects.create(
                project_id=commissioned.pk, period_start=date(2026, 1, 1), events_ingested=1,
            )
    except OperationalError as error:
        assert getattr(error.__cause__, "sqlstate", None) == "HSF01", str(error)
    else:
        raise AssertionError("Schema transition weakened the frozen Django metering guard")
    assert not Usage.objects.filter(project_id=commissioned.pk).exists()
    assert {MAIN, DEV, FINAL} <= set(MigrationRecorder(connection).applied_migrations())

    # A stale main ORM can still create and revoke/delete ordinary credentials
    # and create/delete ordinary HTTP endpoints with the original field list.
    _, stale_fields = key_fields(project.pk)
    stale = OldKey.objects.create(**stale_fields)
    OldKey.objects.filter(pk=stale.pk).update(is_active=False, revoked_at=timezone.now())
    assert not Key.objects.get(pk=stale.pk).is_active
    stale_id = stale.pk
    stale.delete()
    assert not Key.objects.filter(pk=stale_id).exists()
    assert Key.objects.filter(pk=legacy_key.pk).exists()
    old_target = OldEndpoint.objects.create(
        project_id=project.pk, name="Old insert", url="https://fixture.invalid/old",
    )
    old_target_id = old_target.pk
    assert Endpoint.objects.get(pk=old_target_id).signing_protocol == "hookstride_hmac"
    old_target.delete()
    assert not Endpoint.objects.filter(pk=old_target_id).exists()
    OldUsage.objects.filter(pk=usage.pk).update(events_ingested=8)
    assert Usage.objects.get(pk=usage.pk).events_ingested == 8
    with connection.cursor() as cursor:
        cursor.execute(
            """INSERT INTO webhooks_usagemonthly
               (project_id,period_start,events_ingested,monthly_plan_events,
                delivery_attempts,events_delivered,events_failed,updated_at)
               VALUES (%s,%s,0,NULL,0,0,0,now()) RETURNING go_events_ingested""",
            [project.pk, date(2026, 2, 1)],
        )
        assert cursor.fetchone() == (0,)

    # Validate the actual replacement CHECK and immutable key trigger.
    for invalid in ([], ["unknown"], ["usage:read", "events:read"], ["events:read"] * 2):
        _, fields = key_fields(project.pk, invalid)
        deny_integrity(lambda fields=fields: Key.objects.create(**fields))
    deny_integrity(lambda: Key.objects.filter(pk=legacy_key.pk).update(scopes=["events:read"]))
    deny_integrity(lambda: Key.objects.filter(pk=legacy_key.pk).update(project_id=sibling.pk))

    if before:
        scoped, raw, standard, polling = before
        assert Key.objects.get(pk=scoped.pk).scopes == ["events:read", "usage:read"]
        assert Endpoint.objects.get(pk=standard.pk).standard_signing_secret_ciphertext == (
            "synthetic-standard-only"
        )
        assert Endpoint.objects.get(pk=polling.pk).transport == "polling"
    else:
        scoped, raw, standard, polling = dormant_variants(new, commissioned.pk)

    # Existing main code does not issue new scopes or accept the newer token family.
    from apps.api_keys.scopes import scope_catalog
    from apps.billing.go_escrow import GoEscrowConflict
    from apps.controlplane.go_production_config import _project_payload
    from apps.webhooks.authentication import ProjectAPIKeyAuthentication
    from apps.webhooks.models import APIKey as RuntimeKey
    from apps.webhooks.models import Project as RuntimeProject

    assert scope_catalog()["scoped_issuance_available"] is False
    try:
        RuntimeKey.issue(
            project=RuntimeProject.objects.get(pk=commissioned.pk),
            name="Must refuse", scopes=["events:read"],
        )
    except PermissionDenied:
        pass
    else:
        raise AssertionError("Schema state alone enabled key issuance")
    request = APIRequestFactory().get("/api/v1/events/", HTTP_AUTHORIZATION=f"Bearer {raw}")
    try:
        ProjectAPIKeyAuthentication().authenticate(request)
    except AuthenticationFailed:
        pass
    else:
        raise AssertionError("Legacy runtime accepted the uncommissioned scoped token family")
    try:
        _project_payload(
            commissioned.pk,
            SimpleNamespace(
                disabled_reason="", environment="production",
                key_scopes={b"x" * 32: ["usage:read"]},
            ),
            7,
        )
    except GoEscrowConflict:
        pass
    else:
        raise AssertionError("Production publisher admitted unsupported scoped grants")

    # Exact named constraints reject unsafe transport and signing writes.
    deny_integrity(lambda: Endpoint.objects.create(
        project_id=sibling.pk, name="Uncommissioned polling", url="", transport="polling",
        auto_replay_epoch=None, auto_replay_preference=False,
    ))
    # The older production project-scope fence runs before the transport
    # trigger. It deliberately uses a custom SQLSTATE, not a CHECK violation.
    try:
        with transaction.atomic():
            Endpoint.objects.filter(pk=polling.pk).update(project_id=sibling.pk)
    except OperationalError as error:
        assert getattr(error.__cause__, "sqlstate", None) == "HSF03", str(error)
        assert error.__cause__.diag.message_primary == "endpoint project is immutable"
    else:
        raise AssertionError("The production endpoint project-scope fence was not enforced")
    assert Endpoint.objects.get(pk=polling.pk).project_id == commissioned.pk
    deny_integrity(lambda: Endpoint.objects.filter(pk=polling.pk).update(
        url="https://fixture.invalid",
    ))
    deny_integrity(lambda: Endpoint.objects.filter(pk=legacy_endpoint.pk).update(
        transport="polling", url="", auto_replay_epoch=None, auto_replay_preference=False,
        signing_secret_ciphertext="", signing_secret_legacy="",
    ))
    deny_integrity(lambda: Endpoint.objects.filter(pk=standard.pk).update(
        signing_secret_ciphertext="unsafe-legacy-key",
    ))
    deny_integrity(lambda: Endpoint.objects.filter(pk=legacy_endpoint.pk).update(
        auto_replay_max_replays=11,
    ))

    # Actual reverse plans must refuse lossy scope narrowing and both protocol transitions.
    reverse_guard(
        (APP, "0025_scoped_project_key_issuance"),
        "0026_scoped_project_resource_keys", IntegrityError,
    )
    assert Key.objects.filter(pk=scoped.pk, scopes=["events:read", "usage:read"]).exists()
    Key.objects.filter(pk=scoped.pk).delete()  # Disposable fixture only.
    reverse_guard(
        (APP, "0023_endpoint_signing_protocol"),
        "0024_polling_destination_transport", IrreversibleError,
        "Polling destinations would be lost by rollback",
    )
    assert Endpoint.objects.filter(pk=polling.pk, transport="polling").exists()
    Endpoint.objects.filter(pk=polling.pk).delete()  # Disposable fixture only.
    reverse_guard(
        (APP, "0022_endpoint_auto_replay_policy_foundation"),
        "0023_endpoint_signing_protocol", IrreversibleError,
        "Standard Webhooks signing keys would be lost by rollback",
    )
    assert Endpoint.objects.filter(pk=standard.pk, signing_protocol="standard_webhooks").exists()
    assert Endpoint.objects.filter(pk=legacy_endpoint.pk, transport="http").exists()
    print(
        f"PASS: {history} webhooks history; retained identity, legacy ORM, "
        "named scope/transport/signing constraints, restricted runtime and guarded rollback"
    )


run()
