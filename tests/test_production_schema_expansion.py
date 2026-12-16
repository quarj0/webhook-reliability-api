from unittest.mock import Mock

import pytest
from django.core.management.base import CommandError
from django.db import migrations, models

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
