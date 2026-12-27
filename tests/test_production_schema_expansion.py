from unittest.mock import Mock

import pytest
from django.core.management.base import CommandError
from django.db import migrations, models
from django.db.migrations.state import ModelState, ProjectState

from apps.controlplane.management.commands.production_expand_schema import (
    expansion_plan,
    fingerprint,
)


def executor_for(operation, *, atomic=True, backwards=False):
    migration = migrations.Migration("9999_expand_fixture", "controlplane")
    migration.atomic = atomic
    migration.operations = [operation]
    executor = Mock()
    executor.loader.graph.leaf_nodes.return_value = [("controlplane", migration.name)]
    executor.migration_plan.return_value = [(migration, backwards)]
    return executor


def test_only_nullable_scalar_column_expansion_is_accepted():
    executor = executor_for(
        migrations.AddField("projectsubscription", "fixture", models.TextField(null=True))
    )
    _, _, result = expansion_plan(executor)
    assert result == [["controlplane", "9999_expand_fixture"]]
    assert fingerprint("prod", result) != fingerprint("other", result)
    assert fingerprint("prod", result) != fingerprint("prod", [])


@pytest.mark.parametrize("field", [
    models.TextField(),
    models.TextField(null=True, default="fixture"),
    models.IntegerField(null=True, db_default=0),
    models.TextField(null=True, db_index=True),
    models.TextField(null=True, unique=True),
    models.ForeignKey("controlplane.ProjectSubscription", null=True, on_delete=models.CASCADE),
    models.DateTimeField(null=True, auto_now=True),
])
def test_rejects_defaults_constraints_and_non_nullable_fields(field):
    operation = migrations.AddField("projectsubscription", "fixture", field)
    with pytest.raises(CommandError):
        expansion_plan(executor_for(operation))


@pytest.mark.parametrize("operation", [
    migrations.RemoveField("projectsubscription", "fixture"),
    migrations.RunSQL("SELECT 1"),
    migrations.RunPython(migrations.RunPython.noop),
    migrations.AlterField("projectsubscription", "fixture", models.TextField(null=True)),
])
def test_rejects_destructive_or_arbitrary_operations(operation):
    with pytest.raises(CommandError):
        expansion_plan(executor_for(operation))


def test_rejects_non_atomic_and_backward_migrations():
    operation = migrations.AddField("projectsubscription", "fixture", models.TextField(null=True))
    for kwargs in ({"atomic": False}, {"backwards": True}):
        with pytest.raises(CommandError):
            expansion_plan(executor_for(operation, **kwargs))


def reviewed_manifest(operations, *, source_sha256="c" * 64):
    return {
        "schema_version": 1, "old_revision": "a" * 40, "candidate_revision": "b" * 40,
        "database": "prod", "compatibility_proof_sha256": "d" * 64,
        "migrations": [{
            "app": "controlplane", "name": "9999_expand_fixture", "blob_sha": "e" * 40,
            "source_sha256": source_sha256, "operations": operations,
        }],
    }


def test_reviewed_plan_is_exact_source_and_operation_bound(monkeypatch):
    from apps.controlplane.management.commands import production_expand_schema as command

    operation = migrations.RunPython(migrations.RunPython.noop)
    executor = executor_for(operation)
    executor._create_project_state.return_value = ProjectState()
    manifest = reviewed_manifest(["RunPython"])
    monkeypatch.setattr(command, "_source_sha256", lambda _: "c" * 64)
    with pytest.raises(CommandError):
        expansion_plan(executor)
    _, _, result = expansion_plan(executor, manifest)
    assert result == [["controlplane", "9999_expand_fixture"]]
    assert fingerprint("prod", result, manifest) != fingerprint("prod", result)
    with pytest.raises(CommandError, match="source or operations"):
        expansion_plan(executor, reviewed_manifest(["RunPython"], source_sha256="f" * 64))
    with pytest.raises(CommandError, match="source or operations"):
        expansion_plan(executor, reviewed_manifest(["CreateModel"]))
    manifest["migrations"][0]["name"] = "9999_wrong"
    with pytest.raises(CommandError, match="differs"):
        expansion_plan(executor, manifest)


def test_reviewed_alter_field_must_be_choices_only(monkeypatch):
    from apps.controlplane.management.commands import production_expand_schema as command

    before = models.CharField(max_length=20, choices=[("old", "Old")])
    changed = models.CharField(max_length=20, choices=[("old", "Old"), ("new", "New")])

    def fixture(field):
        state = ProjectState()
        state.add_model(ModelState(
            "controlplane", "ProjectSubscription",
            [("id", models.AutoField(primary_key=True)), ("fixture", before.clone())],
        ))
        executor = executor_for(migrations.AlterField("projectsubscription", "fixture", field))
        executor._create_project_state.return_value = state
        return executor

    monkeypatch.setattr(command, "_source_sha256", lambda _: "c" * 64)
    assert expansion_plan(fixture(changed), reviewed_manifest(["AlterField"]))[2]
    with pytest.raises(CommandError, match="choices-only"):
        expansion_plan(
            fixture(models.CharField(max_length=50)), reviewed_manifest(["AlterField"]),
        )


def test_reviewed_empty_plan_requires_recorded_migrations():
    executor = Mock()
    executor.loader.graph.leaf_nodes.return_value = []
    executor.migration_plan.return_value = []
    executor.loader.applied_migrations = {}
    manifest = reviewed_manifest([])
    with pytest.raises(CommandError, match="history"):
        expansion_plan(executor, manifest)
    executor.loader.applied_migrations = {("controlplane", "9999_expand_fixture"): object()}
    assert expansion_plan(executor, manifest)[2] == []

def test_reviewed_legacy_ingress_default_has_exact_identity_and_no_other_field_change(monkeypatch):
    from apps.controlplane.management.commands import production_expand_schema as command

    expected = "527dc76d5e148fc6ae71780f4c9c13dd811ae634203bd1ff168f4dc047074326"
    migration = migrations.Migration("0012_legacy_overlap_defaults", "ingress")
    before = models.BooleanField(default=False)
    exact = migrations.AlterField(
        "incomingsource", "go_managed", models.BooleanField(default=False, db_default=False),
    )
    monkeypatch.setattr(command, "_source_sha256", lambda _: expected)

    def fixture(field):
        state = ProjectState()
        state.add_model(ModelState("ingress", "IncomingSource", [
            ("id", models.AutoField(primary_key=True)), ("go_managed", field.clone()),
        ]))
        return state

    migration.operations = [exact]
    command._reviewed_state_forwards(fixture(before), migration)
    for field in (
        models.BooleanField(default=False, db_default=True),
        models.BooleanField(default=True, db_default=False),
        models.BooleanField(default=False, db_default=False, null=True),
        models.BooleanField(default=False, db_default=False, unique=True),
    ):
        migration.operations = [migrations.AlterField("incomingsource", "go_managed", field)]
        with pytest.raises(CommandError, match="choices-only"):
            command._reviewed_state_forwards(fixture(before), migration)
    migration.operations = [exact]
    with pytest.raises(CommandError, match="choices-only"):
        command._reviewed_state_forwards(
            fixture(models.BooleanField(default=False, db_default=True)), migration,
        )
    migration.name = "0012_other"
    with pytest.raises(CommandError, match="choices-only"):
        command._reviewed_state_forwards(fixture(before), migration)
    migration.name = "0012_legacy_overlap_defaults"
    monkeypatch.setattr(command, "_source_sha256", lambda _: "0" * 64)
    with pytest.raises(CommandError, match="choices-only"):
        command._reviewed_state_forwards(fixture(before), migration)

def test_reviewed_check_removal_is_not_a_general_operation(monkeypatch):
    from apps.controlplane.management.commands import production_expand_schema as command
    from scripts.ops.production_forward_manifest import EXACT_CHECK_REPLACEMENTS, validate

    identity = ("webhooks", "0021_scoped_event_key_issuance")
    blob, source, operations, model, name = EXACT_CHECK_REPLACEMENTS[identity]
    manifest = reviewed_manifest(list(operations), source_sha256=source)
    item = manifest["migrations"][0]
    item.update(app=identity[0], name=identity[1], blob_sha=blob)
    assert validate(manifest) == manifest
    for key, wrong in (
        ("app", "other"), ("name", "0021_other"), ("blob_sha", "a" * 40),
        ("source_sha256", "b" * 64),
        ("operations", ["RemoveConstraint", "RunPython"]),
    ):
        original = item[key]
        item[key] = wrong
        with pytest.raises(ValueError, match="CHECK replacement identity"):
            validate(manifest)
        item[key] = original

    migration = migrations.Migration(identity[1], identity[0])
    remove = migrations.RemoveConstraint(model, name)
    migration.operations = [
        remove, migrations.AddConstraint(
            model, models.CheckConstraint(
                condition=models.Q(scopes__isnull=True), name="replacement",
            ),
        ),
        migrations.RunPython(migrations.RunPython.noop),
    ]
    monkeypatch.setattr(command, "_source_sha256", lambda _: source)

    def state(condition):
        state = ProjectState()
        state.add_model(ModelState(
            "webhooks", "APIKey", [
                ("id", models.AutoField(primary_key=True)), ("scopes", models.JSONField(null=True)),
            ],
            options={"constraints": [models.CheckConstraint(name=name, condition=condition)]},
        ))
        return state

    command._reviewed_check_replacement(state(models.Q(scopes__isnull=True)), migration, remove)
    with pytest.raises(CommandError, match="prior state"):
        command._reviewed_check_replacement(
            state(models.Q(scopes__isnull=False)), migration, remove,
        )
    with pytest.raises(CommandError, match="identity"):
        command._reviewed_check_replacement(
            state(models.Q(scopes__isnull=True)), migration,
            migrations.RemoveConstraint(model, "different"),
        )
    migration.name = "0021_other"
    with pytest.raises(CommandError, match="identity"):
        command._reviewed_check_replacement(state(models.Q(scopes__isnull=True)), migration, remove)


def test_reviewed_legacy_usage_default_is_literal_zero_only(monkeypatch):
    from apps.controlplane.management.commands import production_expand_schema as command

    migration = migrations.Migration("0021_legacy_overlap_defaults", "webhooks")
    monkeypatch.setattr(command, "_source_sha256", lambda _: command.LEGACY_USAGE_DEFAULT_SHA256)
    old = models.PositiveBigIntegerField(default=0, editable=False)

    def operation(**kwargs):
        return migrations.AlterField(
            "usagemonthly", "go_events_ingested",
            models.PositiveBigIntegerField(**kwargs),
        )

    exact = operation(default=0, db_default=0, editable=False)
    assert command._reviewed_legacy_usage_default(migration, exact, old)
    for wrong in (
        operation(default=0, db_default=1, editable=False),
        operation(default=0, db_default=False, editable=False),
        operation(default=1, db_default=0, editable=False),
        operation(default=0, db_default=0, editable=False, null=True),
    ):
        assert not command._reviewed_legacy_usage_default(migration, wrong, old)
    assert not command._reviewed_legacy_usage_default(
        migration, exact, models.PositiveBigIntegerField(default=False, editable=False),
    )
    migration.name = "0021_other"
    assert not command._reviewed_legacy_usage_default(migration, exact, old)

def test_initial_check_replacements_require_one_exact_chain():
    from apps.controlplane.management.commands import production_expand_schema as command

    reviewed = {"migrations": [{"app": "webhooks", "name": "0021_scoped_event_key_issuance"}]}
    with pytest.raises(CommandError, match="one exact chain"):
        command._verify_initial_replacement_catalog(reviewed, applying=False)


@pytest.mark.parametrize("model,name,kind,value,kwargs", [
    ("billingrecord", "provider_status", models.CharField, "", {"max_length": 20, "blank": True}),
    ("billingrecord", "team_allowance_window", models.CharField, "calendar_month",
     {"max_length": 20}),
    ("billingrecord", "unissued_checkout_identity", models.CharField, "",
     {"max_length": 64, "blank": True}),
    ("controltoken", "dashboard_without_mfa", models.BooleanField, False, {}),
    ("usermfa", "enrollment_deferred", models.BooleanField, False, {}),
])
def test_exact_controlplane_legacy_defaults_only(monkeypatch, model, name, kind, value, kwargs):
    from apps.controlplane.management.commands import production_expand_schema as command

    migration = migrations.Migration("0014_legacy_overlap_defaults", "controlplane")
    before = kind(default=value, **kwargs)
    exact = migrations.AlterField(model, name, kind(default=value, db_default=value, **kwargs))
    migration.operations = [exact] * 5
    monkeypatch.setattr(
        command, "_source_sha256", lambda _: command.CONTROLPLANE_LEGACY_DEFAULT_SHA256,
    )
    assert command._reviewed_controlplane_default(migration, exact, before)
    wrong = not value if kind is models.BooleanField else "other"
    for operation in (
        migrations.AlterField(model, name, kind(default=value, db_default=wrong, **kwargs)),
        migrations.AlterField(
            model, name, kind(default=value, db_default=value, null=True, **kwargs),
        ),
        migrations.AlterField(model, name, kind(default=wrong, db_default=value, **kwargs)),
        migrations.AlterField(model, "other", kind(default=value, db_default=value, **kwargs)),
    ):
        assert not command._reviewed_controlplane_default(migration, operation, before)
    assert not command._reviewed_controlplane_default(
        migration, exact, kind(default=wrong, **kwargs),
    )
    migration.name = "0014_other"
    assert not command._reviewed_controlplane_default(migration, exact, before)
    migration.name = "0014_legacy_overlap_defaults"
    monkeypatch.setattr(command, "_source_sha256", lambda _: "0" * 64)
    assert not command._reviewed_controlplane_default(migration, exact, before)


def test_exact_cli_writer_default_and_atomic_chain(monkeypatch):
    from apps.controlplane.management.commands import production_expand_schema as command

    migration = migrations.Migration("0021_clidevice_legacy_writer_default", "controlplane")
    before = models.CharField(max_length=20, blank=True, default="", editable=False)
    exact = migrations.AlterField(
        "controltoken", "purpose",
        models.CharField(max_length=20, blank=True, default="", db_default="", editable=False),
    )
    reversibility = migrations.RunPython(migrations.RunPython.noop)
    migration.operations = [reversibility, exact, reversibility]
    monkeypatch.setattr(command, "_source_sha256", lambda _: command.CLI_WRITER_DEFAULT_SHA256)
    assert command._reviewed_controlplane_default(migration, exact, before)
    assert not command._reviewed_controlplane_default(
        migration, migrations.AlterField("controltoken", "purpose", models.CharField(
            max_length=20, blank=True, default="", db_default="cli", editable=False,
        )), before,
    )
    migration.operations = [exact]
    assert not command._reviewed_controlplane_default(migration, exact, before)

    entries = [
        {"app": app, "name": name, "source_sha256": digest, "operations": list(ops)}
        for app, name, digest, ops in command._CLI_WRITER_CHAIN
    ]
    command._verify_cli_writer_chain({"migrations": entries})
    legacy = {"app": "controlplane", "name": "0014_legacy_overlap_defaults"}
    command._verify_cli_writer_chain({"migrations": [legacy, *entries]})
    with pytest.raises(CommandError, match="legacy writer defaults must precede"):
        command._verify_cli_writer_chain({"migrations": [*entries, legacy]})
    command._verify_cli_writer_chain({"migrations": []})
    for wrong in (
        entries[:2], entries[1:], list(reversed(entries)),
        [*entries[:2], {**entries[-1], "source_sha256": "0" * 64}],
        [*entries[:2], {**entries[-1], "operations": ["AlterField"]}],
    ):
        with pytest.raises(CommandError, match="CLI token writer migration chain"):
            command._verify_cli_writer_chain({"migrations": wrong})
