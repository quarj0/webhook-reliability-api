"""Apply narrow automatic or explicitly reviewed forward PostgreSQL migrations."""

import hashlib
import inspect
import json
from itertools import combinations
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError
from django.db import connection, migrations, models, transaction
from django.db.migrations.executor import MigrationExecutor

from scripts.ops.production_forward_manifest import (
    EXACT_CHECK_REPLACEMENTS,
    decode,
    manifest_digest,
)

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


LEGACY_USAGE_DEFAULT_SHA256 = "b65836a2ae3f450c733d1e304fc21be55d428262d6d09dc06d2fe5d98d4ba912"


def _reviewed_legacy_usage_default(migration, operation, before):
    """Only the immutable legacy usage node may add literal zero DB default."""
    if ((migration.app_label, migration.name) != ("webhooks", "0021_legacy_overlap_defaults")
            or _source_sha256(migration) != LEGACY_USAGE_DEFAULT_SHA256
            or (operation.model_name_lower, operation.name) !=
            ("usagemonthly", "go_events_ingested")
            or type(before) is not models.PositiveBigIntegerField
            or type(operation.field) is not models.PositiveBigIntegerField
            or type(before.default) is not int or before.default != 0
            or type(operation.field.default) is not int or operation.field.default != 0
            or before.has_db_default()
            or type(operation.field.db_default) is not int or operation.field.db_default != 0):
        return False
    _, before_path, before_args, before_kwargs = before.deconstruct()
    _, after_path, after_args, after_kwargs = operation.field.deconstruct()
    after_kwargs.pop("db_default")
    return (before_path, before_args, before_kwargs) == (after_path, after_args, after_kwargs)


def _scope_check(scope_names):
    condition = models.Q(scopes__isnull=True)
    for length in range(1, len(scope_names) + 1):
        for grant in combinations(scope_names, length):
            condition |= models.Q(scopes=list(grant))
    return condition


def _reviewed_check_replacement(state, migration, operation):
    """No generic DROP: exact prior CHECK state and immutable replacement node."""
    exact = EXACT_CHECK_REPLACEMENTS.get((migration.app_label, migration.name))
    if (exact is None or _source_sha256(migration) != exact[1]
            or tuple(type(op).__name__ for op in migration.operations) != exact[2]
            or (operation.model_name_lower, operation.name) != exact[3:]):
        raise CommandError("Unsupported reviewed CHECK replacement identity.")
    if migration.name == "0024_polling_destination_transport":
        condition = models.Q(transport="http")
    elif migration.name == "0021_scoped_event_key_issuance":
        condition = models.Q(scopes__isnull=True)
    elif migration.name == "0025_scoped_project_key_issuance":
        condition = _scope_check(("events:read", "events:write"))
    else:
        condition = _scope_check(("events:read", "events:replay", "events:write", "metrics:read"))
    expected = models.CheckConstraint(name=operation.name, condition=condition)
    prior = [item for item in state.models[
        (migration.app_label, operation.model_name_lower)
    ].options.get("constraints", ()) if item.name == operation.name]
    if (len(prior) != 1 or type(prior[0]) is not models.CheckConstraint
            or prior[0].deconstruct() != expected.deconstruct()):
        raise CommandError("Reviewed CHECK prior state changed.")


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
                    and not _reviewed_legacy_source_default(migration, operation, before)
                    and not _reviewed_legacy_usage_default(migration, operation, before)):
                raise CommandError(
                    "Reviewed AlterField must be choices-only or an exact legacy default."
                )
        if type(operation) is migrations.RemoveConstraint:
            _reviewed_check_replacement(state, migration, operation)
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
                           and type(op) is not migrations.RemoveConstraint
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


def _verify_initial_replacement_catalog(reviewed, *, applying):
    """This initial schema release must replace the full known legacy chain."""
    names = {(item["app"], item["name"]) for item in reviewed["migrations"]}
    selected = names & set(EXACT_CHECK_REPLACEMENTS)
    if not selected:
        return
    if selected != set(EXACT_CHECK_REPLACEMENTS):
        raise CommandError("Reviewed initial CHECK replacements must apply in one exact chain.")
    expected = (
        ("webhooks_apikey", "wh_api_key_legacy_scope_only", "CHECK (scopes IS NULL)"),
        ("webhooks_endpoint", "wh_endpoint_http_transport_only",
         "CHECK (transport::text = 'http'::text)"),
    )
    with connection.cursor() as cursor:
        if applying:
            # Existing migration timeout/advisory lease apply; hold these
            # exact two tables only until the already atomic forward commit.
            cursor.execute(
                "LOCK TABLE public.webhooks_apikey, public.webhooks_endpoint "
                "IN ACCESS EXCLUSIVE MODE"
            )
        for table, name, definition in expected:
            cursor.execute(
                """
                SELECT pg_get_constraintdef(c.oid,true) FROM pg_constraint c
                JOIN pg_class t ON t.oid=c.conrelid
                JOIN pg_namespace n ON n.oid=t.relnamespace
                WHERE n.nspname='public' AND t.relname=%s AND c.conname=%s
                    AND c.contype='c' AND c.convalidated
                """,
                [table, name],
            )
            if cursor.fetchall() != [(definition,)]:
                raise CommandError("Reviewed initial CHECK catalog differs from legacy source.")


def _catalog_check(cursor, table, name, expected):
    cursor.execute(
        """
        SELECT count(*), count(*) FILTER (WHERE c.contype='c' AND c.convalidated)
        FROM pg_constraint c
        JOIN pg_class t ON t.oid=c.conrelid
        JOIN pg_namespace n ON n.oid=t.relnamespace
        WHERE n.nspname='public' AND t.relname=%s AND c.conname=%s
        """,
        [table, name],
    )
    if cursor.fetchone() != (int(expected), int(expected)):
        raise CommandError("Reviewed CHECK replacement catalog differs.")


def _catalog_guard_trigger(cursor, table, trigger, function):
    cursor.execute(
        """
        SELECT count(*) FROM pg_trigger g
        JOIN pg_class t ON t.oid=g.tgrelid
        JOIN pg_namespace n ON n.oid=t.relnamespace
        JOIN pg_proc p ON p.oid=g.tgfoid
        JOIN pg_namespace pn ON pn.oid=p.pronamespace
        WHERE n.nspname='public' AND t.relname=%s AND g.tgname=%s
          AND NOT g.tgisinternal AND g.tgenabled IN ('O','A')
          AND pn.nspname='public' AND p.proname=%s AND NOT p.prosecdef
          AND p.proconfig @> ARRAY['search_path=pg_catalog']
        """,
        [table, trigger, function],
    )
    if cursor.fetchone()[0] != 1:
        raise CommandError("Reviewed CHECK replacement trigger differs.")


def _verify_reviewed_replacement_catalog(reviewed):
    """Check exact known replacement postconditions, before the durable commit."""
    names = {(item["app"], item["name"]) for item in reviewed["migrations"]}
    scopes = {
        ("webhooks", "0021_scoped_event_key_issuance"),
        ("webhooks", "0025_scoped_project_key_issuance"),
        ("webhooks", "0026_scoped_project_resource_keys"),
    }
    transport = ("webhooks", "0024_polling_destination_transport")
    if not (names & scopes or transport in names):
        return
    with connection.cursor() as cursor:
        if names & scopes:
            canonical = ("webhooks", "0026_scoped_project_resource_keys") in names
            _catalog_check(cursor, "webhooks_apikey", "wh_api_key_legacy_scope_only", False)
            _catalog_check(
                cursor, "webhooks_apikey", "wh_api_key_event_scopes_only", not canonical,
            )
            _catalog_guard_trigger(
                cursor, "webhooks_apikey", "wh_immutable_project_key_grants",
                "hookstride_immutable_project_key_grants",
            )
            _catalog_check(cursor, "webhooks_apikey", "wh_api_key_project_scopes_v3", canonical)
            if canonical:
                cursor.execute(
                    """
                    SELECT count(*) FROM pg_proc p
                    JOIN pg_namespace n ON n.oid=p.pronamespace
                    WHERE n.nspname='public' AND p.oid=to_regprocedure(
                        'public.hookstride_project_scope_set_valid(jsonb)')
                      AND NOT p.prosecdef AND p.provolatile='i'
                      AND p.proconfig @> ARRAY['search_path=pg_catalog']
                    """
                )
                if cursor.fetchone()[0] != 1:
                    raise CommandError("Reviewed canonical project scope validator differs.")
                cursor.execute(
                    """
                    SELECT public.hookstride_project_scope_set_valid(NULL),
                           public.hookstride_project_scope_set_valid(%s::jsonb),
                           public.hookstride_project_scope_set_valid(%s::jsonb),
                           public.hookstride_project_scope_set_valid(%s::jsonb),
                           public.hookstride_project_scope_set_valid(%s::jsonb),
                           public.hookstride_project_scope_set_valid(%s::jsonb)
                    """,
                    [
                        '["events:read","metrics:read"]', '[]',
                        '["events:write","events:read"]',
                        '["events:read","events:read"]', '["other:scope"]',
                    ],
                )
                if cursor.fetchone() != (True, True, False, False, False, False):
                    raise CommandError(
                        "Reviewed canonical project scope validator behavior differs."
                    )
        if transport in names:
            _catalog_check(cursor, "webhooks_endpoint", "wh_endpoint_http_transport_only", False)
            _catalog_check(cursor, "webhooks_endpoint", "wh_endpoint_transport_fields_valid", True)
            _catalog_guard_trigger(
                cursor, "webhooks_endpoint", "wh_endpoint_transport_guard",
                "wh_endpoint_transport_guard",
            )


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
            if reviewed is not None and plan and approval is None:
                _verify_initial_replacement_catalog(reviewed, applying=False)
            digest = fingerprint(database, result, reviewed)
            if approval is not None:
                if approval != digest:
                    raise CommandError("Pending migration plan changed; refusing writes.")
                if plan:
                    if reviewed is not None:
                        _verify_initial_replacement_catalog(reviewed, applying=True)
                    executor.migrate(targets, plan=plan)
                if MigrationExecutor(connection).migration_plan(targets):
                    raise CommandError("Schema expansion did not complete.")
            if reviewed is not None and (approval is not None or not plan):
                _verify_reviewed_replacement_catalog(reviewed)
            self.stdout.write(json.dumps({
                "database": database, "migrations": result, "plan_sha256": digest,
                "applied": approval is not None,
            }, sort_keys=True))
