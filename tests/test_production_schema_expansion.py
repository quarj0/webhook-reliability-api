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
