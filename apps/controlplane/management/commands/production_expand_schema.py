"""Apply narrow automatic or explicitly reviewed forward PostgreSQL migrations."""

import hashlib
import inspect
import json
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError
from django.db import connection, migrations, models, transaction
from django.db.migrations.executor import MigrationExecutor

from scripts.ops.production_forward_manifest import decode, manifest_digest

# A nullable, unconstrained scalar column with no default does not rewrite
# existing PostgreSQL rows. All other operations require a reviewed migration
# strategy, rather than guessing from the filename or a developer assertion.
SCALAR_FIELDS = {
    models.BooleanField, models.CharField, models.TextField, models.IntegerField,
    models.BigIntegerField, models.SmallIntegerField, models.FloatField,
    models.DecimalField, models.DateField, models.DateTimeField, models.UUIDField,
    models.BinaryField, models.JSONField,
}
LOCK_ID = 731092628104232817


REVIEWED_OPERATION_TYPES = {
    migrations.CreateModel, migrations.AddField, migrations.AlterField,
    migrations.AddConstraint, migrations.AddIndex, migrations.RunPython,
}


def _source_sha256(migration):
    try:
        path = Path(inspect.getfile(type(migration)))
        if (path.suffix != ".py" or path.is_symlink() or not path.is_file()
                or path.stat().st_size > 1024 * 1024):
            raise ValueError
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except (OSError, TypeError, ValueError) as exc:
        raise CommandError("Reviewed migration source identity unavailable.") from exc


LEGACY_SOURCE_DEFAULT_SHA256 = "527dc76d5e148fc6ae71780f4c9c13dd811ae634203bd1ff168f4dc047074326"


def _reviewed_legacy_source_default(migration, operation, before):
    """Only the exact historical compatibility node may add this DB default."""
    if ((migration.app_label, migration.name) !=
            ("ingress", "0012_legacy_overlap_defaults")
            or _source_sha256(migration) != LEGACY_SOURCE_DEFAULT_SHA256
            or (operation.model_name_lower, operation.name) != ("incomingsource", "go_managed")
            or type(before) is not models.BooleanField
            or type(operation.field) is not models.BooleanField
            or before.default is not False or operation.field.default is not False
            or before.has_db_default() or operation.field.db_default is not False):
        return False
    _, before_path, before_args, before_kwargs = before.deconstruct()
    _, after_path, after_args, after_kwargs = operation.field.deconstruct()
    after_kwargs.pop("db_default")
    return (before_path, before_args, before_kwargs) == (after_path, after_args, after_kwargs)


def _reviewed_state_forwards(state, migration):
    """Keep even explicit reviews away from arbitrary field type rewrites."""
    for operation in migration.operations:
        if type(operation) is migrations.AlterField:
            before = state.models[(migration.app_label, operation.model_name_lower)].fields[
                operation.name
            ]
            _, old_path, old_args, old_kwargs = before.deconstruct()
            _, new_path, new_args, new_kwargs = operation.field.deconstruct()
            old_kwargs.pop("choices", None)
            new_kwargs.pop("choices", None)
            if ((old_path, old_args, old_kwargs) != (new_path, new_args, new_kwargs)
                    and not _reviewed_legacy_source_default(migration, operation, before)):
                raise CommandError(
                    "Reviewed AlterField must be choices-only or the exact legacy source default."
                )
        if (
            type(operation) is migrations.AddConstraint
            and type(operation.constraint) not in {models.CheckConstraint, models.UniqueConstraint}
        ):
            raise CommandError("Unsupported reviewed constraint type.")
        if type(operation) is migrations.AddIndex and type(operation.index) is not models.Index:
            raise CommandError("Unsupported reviewed index type.")
        operation.state_forwards(migration.app_label, state)


def expansion_plan(executor, reviewed=None):
    executor.loader.check_consistent_history(connection)
    targets = executor.loader.graph.leaf_nodes()
    plan = executor.migration_plan(targets)
    result = []
    reviewed_state = None
    if reviewed is not None:
        expected = [(item["app"], item["name"]) for item in reviewed["migrations"]]
        pending = [(migration.app_label, migration.name) for migration, _ in plan]
        if not pending:
            if not set(expected) <= set(executor.loader.applied_migrations):
                raise CommandError("Reviewed migration history is incomplete.")
        elif pending != expected:
            raise CommandError("Reviewed migration plan differs from pending migrations.")
        else:
            reviewed_state = executor._create_project_state(with_applied_migrations=True)
    for index, (migration, backwards) in enumerate(plan):
        if backwards or not migration.atomic or migration.replaces:
            raise CommandError("Migration is not an atomic forward schema expansion.")
        if reviewed is not None:
            item = reviewed["migrations"][index]
            if (_source_sha256(migration) != item["source_sha256"]
                    or any(type(op) not in REVIEWED_OPERATION_TYPES
                           for op in migration.operations)
                    or [type(op).__name__ for op in migration.operations] != item["operations"]):
                raise CommandError("Reviewed migration source or operations changed.")
            _reviewed_state_forwards(reviewed_state, migration)
            result.append([migration.app_label, migration.name])
            continue
        if not migration.operations:
            raise CommandError("Migration is not an atomic forward schema expansion.")
        for operation in migration.operations:
            if type(operation) is not migrations.AddField:
                raise CommandError("Migration contains an unsupported schema operation.")
            field = operation.field
            if (
                type(field) not in SCALAR_FIELDS or not field.null
                or field.has_default() or field.has_db_default()
                or field.primary_key or field.unique or field.db_index
                or field.generated or field.remote_field is not None
                or getattr(field, "db_comment", None) is not None
                or getattr(field, "db_collation", None) is not None
                or getattr(field, "auto_now", False) or getattr(field, "auto_now_add", False)
                or not operation.preserve_default
            ):
                raise CommandError("Migration is not an unconstrained nullable column addition.")
        result.append([migration.app_label, migration.name])
    return targets, plan, result


def fingerprint(database, result, reviewed=None):
    value = {"database": database, "migrations": result}
    if reviewed is not None:
        value["reviewed_manifest_sha256"] = manifest_digest(reviewed)
    payload = json.dumps(value, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode()).hexdigest()


class Command(BaseCommand):
    help = "Inspect or apply narrow automatic or explicitly reviewed forward schema expansions."

    def add_arguments(self, parser):
        parser.add_argument("--expected-database", required=True)
        parser.add_argument("--apply-plan", metavar="SHA256")
        parser.add_argument("--reviewed-forward-manifest", metavar="JSON")

    def handle(self, *args, **options):
        if connection.vendor != "postgresql":
            raise CommandError("Production schema expansion requires PostgreSQL.")
        expected = options["expected_database"]
        approval = options["apply_plan"]
        reviewed = None
        if options["reviewed_forward_manifest"] is not None:
            try:
                reviewed = decode(options["reviewed_forward_manifest"])
                if reviewed["database"] != expected:
                    raise ValueError("Database mismatch")
            except (ValueError, TypeError, UnicodeError) as exc:
                raise CommandError("Invalid reviewed forward migration manifest.") from exc
        with transaction.atomic(durable=True):
            with connection.cursor() as cursor:
                if approval is None:
                    cursor.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
                cursor.execute("SET LOCAL lock_timeout = '2s'")
                cursor.execute("SET LOCAL statement_timeout = '30s'")
                cursor.execute("SELECT current_database(), pg_is_in_recovery()")
                database, replica = cursor.fetchone()
                if database != expected or replica:
                    raise CommandError("Unexpected database identity or read-only replica.")
                if approval is not None:
                    cursor.execute("SELECT pg_try_advisory_xact_lock(%s)", [LOCK_ID])
                    if cursor.fetchone()[0] is not True:
                        raise CommandError("Another schema expansion is in progress.")
            executor = MigrationExecutor(connection)
            targets, plan, result = expansion_plan(executor, reviewed)
            digest = fingerprint(database, result, reviewed)
            if approval is not None:
                if approval != digest:
                    raise CommandError("Pending migration plan changed; refusing writes.")
                if plan:
                    executor.migrate(targets, plan=plan)
                if MigrationExecutor(connection).migration_plan(targets):
                    raise CommandError("Schema expansion did not complete.")
            self.stdout.write(json.dumps({
                "database": database, "migrations": result, "plan_sha256": digest,
                "applied": approval is not None,
            }, sort_keys=True))
