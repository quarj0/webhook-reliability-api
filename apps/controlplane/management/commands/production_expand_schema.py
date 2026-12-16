"""Apply a deliberately narrow class of online-compatible PostgreSQL migrations."""

import hashlib
import json

from django.core.management.base import BaseCommand, CommandError
from django.db import connection, migrations, models, transaction
from django.db.migrations.executor import MigrationExecutor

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


def expansion_plan(executor):
    executor.loader.check_consistent_history(connection)
    targets = executor.loader.graph.leaf_nodes()
    plan = executor.migration_plan(targets)
    result = []
    for migration, backwards in plan:
        if backwards or not migration.atomic or migration.replaces or not migration.operations:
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


def fingerprint(database, result):
    payload = json.dumps(
        {"database": database, "migrations": result}, sort_keys=True, separators=(",", ":"),
    )
    return hashlib.sha256(payload.encode()).hexdigest()


class Command(BaseCommand):
    help = "Inspect or apply only online-compatible forward schema expansions."

    def add_arguments(self, parser):
        parser.add_argument("--expected-database", required=True)
        parser.add_argument("--apply-plan", metavar="SHA256")

    def handle(self, *args, **options):
        if connection.vendor != "postgresql":
            raise CommandError("Production schema expansion requires PostgreSQL.")
        expected = options["expected_database"]
        approval = options["apply_plan"]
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
            targets, plan, result = expansion_plan(executor)
            digest = fingerprint(database, result)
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
