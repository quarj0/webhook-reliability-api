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
        cursor.execute("SELECT current_setting('search_path')")
        previous_path = cursor.fetchone()[0]
        cursor.execute("SELECT set_config('search_path','pg_catalog',true)")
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
        cursor.execute("SELECT set_config('search_path',%s,true)", [previous_path])


# Exact PostgreSQL 18.7 pretty-printed definitions from the immutable
# reviewed source, rendered with search_path=pg_catalog to qualify public
# objects consistently. Any version/semantic drift needs a fresh review.
POST_CHECK_SHA256 = {
    "wh_api_key_project_scopes_v3":
        "2908edc2a56f03e781feaa2a00fb735437daeb3fc725393419097b682be26810",
    "wh_endpoint_transport_fields_valid":
        "6075127ba8176bf207d13c6a2301aea4254f1d308ae2fdbcd33624b01529e554",
}
POST_TRIGGER_SHA256 = {
    "wh_immutable_project_key_grants": (
        "360c01221e4107d08614c52b46261dfbe33e38b0e10bb93f28406fdde5b2e001",
        "202e7be9f70012e48f6536148ae30c17344b564b124202e6a466a2f38ab5b6c9",
    ),
    "wh_endpoint_transport_guard": (
        "157603ead68671e3980f574013b6bc8fca46e9506050c40b05e4d0047e370724",
        "733744c5941336ed1b9b814383b765f21f9ac0584d7cdeb3b3884310beca5329",
    ),
}
POST_SCOPE_VALIDATOR_SHA256 = (
    "cfc0bd47e2e514f07c1f59c6158de551bce0c1e4dccd9a0598e34129cddde213"
)


def _definition_matches(value, digest):
    return type(value) is str and hashlib.sha256(value.encode()).hexdigest() == digest


def _catalog_check(cursor, table, name, expected):
    cursor.execute(
        """
        SELECT c.contype,c.convalidated,pg_get_constraintdef(c.oid,true)
        FROM pg_constraint c
        JOIN pg_class t ON t.oid=c.conrelid
        JOIN pg_namespace n ON n.oid=t.relnamespace
        WHERE n.nspname='public' AND t.relname=%s AND c.conname=%s
        """,
        [table, name],
    )
    rows = cursor.fetchall()
    if not expected:
        if rows:
            raise CommandError("Reviewed obsolete CHECK still present.")
        return
    if (len(rows) != 1 or rows[0][:2] != ("c", True)
            or not _definition_matches(rows[0][2], POST_CHECK_SHA256[name])):
        raise CommandError("Reviewed CHECK replacement definition differs.")


def _catalog_guard_trigger(cursor, table, trigger, function):
    cursor.execute(
        """
        SELECT pg_get_triggerdef(g.oid,true),pg_get_functiondef(p.oid)
        FROM pg_trigger g
        JOIN pg_class t ON t.oid=g.tgrelid
        JOIN pg_namespace n ON n.oid=t.relnamespace
        JOIN pg_proc p ON p.oid=g.tgfoid
        JOIN pg_namespace pn ON pn.oid=p.pronamespace
        WHERE n.nspname='public' AND t.relname=%s AND g.tgname=%s
          AND NOT g.tgisinternal AND g.tgenabled='O'
          AND pn.nspname='public' AND p.proname=%s AND NOT p.prosecdef
          AND p.proowner=t.relowner
          AND p.proconfig @> ARRAY['search_path=pg_catalog']
        """,
        [table, trigger, function],
    )
    rows = cursor.fetchall()
    expected_trigger, expected_function = POST_TRIGGER_SHA256[trigger]
    if (len(rows) != 1 or not _definition_matches(rows[0][0], expected_trigger)
            or not _definition_matches(rows[0][1], expected_function)):
        raise CommandError("Reviewed CHECK replacement trigger/function definition differs.")


def _verify_reviewed_replacement_catalog(reviewed):
    """Verify exact known final definitions, not only names or metadata."""
    names = {(item["app"], item["name"]) for item in reviewed["migrations"]}
    selected = names & set(EXACT_CHECK_REPLACEMENTS)
    if not selected:
        return
    if selected != set(EXACT_CHECK_REPLACEMENTS):
        raise CommandError("Reviewed initial CHECK replacements must apply in one exact chain.")
    with connection.cursor() as cursor:
        cursor.execute("SELECT current_setting('search_path')")
        previous_path = cursor.fetchone()[0]
        cursor.execute("SELECT set_config('search_path','pg_catalog',true)")
        _catalog_check(cursor, "webhooks_apikey", "wh_api_key_legacy_scope_only", False)
        _catalog_check(cursor, "webhooks_apikey", "wh_api_key_event_scopes_only", False)
        _catalog_check(cursor, "webhooks_apikey", "wh_api_key_project_scopes_v3", True)
        _catalog_guard_trigger(
            cursor, "webhooks_apikey", "wh_immutable_project_key_grants",
            "hookstride_immutable_project_key_grants",
        )
        cursor.execute(
            """
            SELECT pg_get_functiondef(p.oid) FROM pg_proc p
            JOIN pg_namespace n ON n.oid=p.pronamespace
            WHERE n.nspname='public' AND p.oid=to_regprocedure(
                'public.hookstride_project_scope_set_valid(jsonb)')
              AND NOT p.prosecdef AND p.provolatile='i'
              AND p.proowner=(SELECT relowner FROM pg_class
                  WHERE oid=to_regclass('public.webhooks_apikey'))
              AND p.proconfig @> ARRAY['search_path=pg_catalog']
            """
        )
        rows = cursor.fetchall()
        if len(rows) != 1 or not _definition_matches(rows[0][0], POST_SCOPE_VALIDATOR_SHA256):
            raise CommandError("Reviewed canonical project scope validator definition differs.")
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
            raise CommandError("Reviewed canonical project scope validator behavior differs.")
        _catalog_check(cursor, "webhooks_endpoint", "wh_endpoint_http_transport_only", False)
        _catalog_check(cursor, "webhooks_endpoint", "wh_endpoint_transport_fields_valid", True)
        _catalog_guard_trigger(
            cursor, "webhooks_endpoint", "wh_endpoint_transport_guard",
            "wh_endpoint_transport_guard",
        )
        # On any mismatch the durable transaction rolls back. Restore the
        # previous path for the successful command only.
        cursor.execute("SELECT set_config('search_path',%s,true)", [previous_path])



# Exact initial dormant Testing tables from the reviewed ingress chain.
TESTING_CREATE_NODES = {
    ("ingress", "0011_dormant_testing_commissioning"),
    ("ingress", "0014_testing_simulation_receipt"),
    ("ingress", "0015_workspace_testing_projects_and_simulations"),
    ("ingress", "0016_testing_workspace_resources"),
    ("ingress", "0017_testing_metadata_recovery"),
}
TESTING_TABLES = (
    "ingress_testingcommissioningbinding",
    "ingress_testingcommissioningintent",
    "ingress_testingcommissioningoutbox",
    "ingress_testingsimulationreceipt",
    "ingress_testingworkspaceproject",
    "ingress_testingworkspacesimulation",
    "ingress_testingworkspaceapikey",
    "ingress_testingworkspacedestination",
    "ingress_testingworkspacesimulationdelivery",
    "ingress_testingworkspacesource",
    "ingress_testingworkspaceroute",
    "ingress_testingworkspacesimulationattempt",
)
REVIEWED_LEGACY_RLS = (
    "auth_group",
    "auth_group_permissions",
    "auth_permission",
    "auth_user",
    "auth_user_groups",
    "auth_user_user_permissions",
    "controlplane_accountmembership",
    "controlplane_controltoken",
    "controlplane_externalconsumeridentity",
    "controlplane_projectsubscription",
    "controlplane_subscriptionevent",
    "django_admin_log",
    "django_content_type",
    "django_migrations",
    "django_session",
    "ingress_eventroute",
    "ingress_incomingdelivery",
    "ingress_incomingmessage",
    "ingress_incomingsource",
    "ingress_referencebinding",
    "webhooks_account",
    "webhooks_apikey",
    "webhooks_deliveryattempt",
    "webhooks_endpoint",
    "webhooks_event",
    "webhooks_project",
    "webhooks_usagemonthly",
)


def _verify_testing_legacy_rls():
    with connection.cursor() as cursor:
        cursor.execute("""
            SELECT c.relname,c.relrowsecurity,c.relforcerowsecurity
            FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
            WHERE n.nspname='public' AND c.relkind='r'
              AND (c.relrowsecurity OR c.relforcerowsecurity)
            ORDER BY c.relname
        """)
        if cursor.fetchall() != [(name, True, False)
                                 for name in sorted(REVIEWED_LEGACY_RLS)]:
            raise CommandError("Reviewed legacy RLS profile differs.")
        cursor.execute("""
            SELECT EXISTS(SELECT FROM pg_policy p JOIN pg_class c ON c.oid=p.polrelid
                JOIN pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname='public')
        """)
        if cursor.fetchone() != (False,):
            raise CommandError("Reviewed legacy RLS policy inventory differs.")


def _testing_backup_default(reviewed):
    selected = {(item["app"], item["name"]) for item in reviewed["migrations"]}
    if not selected & TESTING_CREATE_NODES:
        return None
    if not TESTING_CREATE_NODES <= selected:
        raise CommandError("Reviewed initial Testing tables require their exact creation chain.")
    _verify_testing_legacy_rls()
    with connection.cursor() as cursor:
        cursor.execute("""
            SELECT coalesce(n.nspname,'<global>'),
                CASE WHEN a.grantee=0 THEN 'PUBLIC' ELSE pg_get_userbyid(a.grantee) END,
                a.privilege_type,a.is_grantable,a.grantor=d.defaclrole
            FROM pg_default_acl d LEFT JOIN pg_namespace n ON n.oid=d.defaclnamespace
            CROSS JOIN LATERAL aclexplode(d.defaclacl) a
            WHERE d.defaclrole=current_user::regrole::oid AND d.defaclobjtype='r'
              AND (d.defaclnamespace=0 OR n.nspname='public') AND a.grantee<>d.defaclrole
            ORDER BY 1,2,3,4,5
        """)
        grants = cursor.fetchall()
        if grants == []:
            return False
        if grants != [("public", "hookstride_backup", "SELECT", False, True)]:
            raise CommandError("Unreviewed Testing-table default grant.")
        # Backup can intentionally bypass old RLS to make a complete archive,
        # but may never gain writes or become assumable by ordinary roles.
        cursor.execute("""
            SELECT r.rolcanlogin AND NOT(r.rolsuper OR r.rolcreatedb OR r.rolcreaterole
                    OR r.rolreplication)
              AND NOT EXISTS(SELECT FROM pg_auth_members m WHERE m.member=r.oid)
              AND NOT EXISTS(SELECT FROM pg_auth_members m JOIN pg_roles member
                    ON member.oid=m.member WHERE m.roleid=r.oid AND NOT member.rolsuper)
              AND NOT has_database_privilege(r.oid,current_database(),
                    'CREATE,CONNECT WITH GRANT OPTION,TEMPORARY WITH GRANT OPTION')
              AND NOT EXISTS(SELECT FROM pg_namespace n
                    WHERE left(n.nspname,3)<>'pg_' AND n.nspname<>'information_schema'
                      AND has_schema_privilege(r.oid,n.oid,'CREATE,USAGE WITH GRANT OPTION'))
              AND NOT EXISTS(SELECT FROM pg_class t JOIN pg_namespace n ON n.oid=t.relnamespace
                    WHERE left(n.nspname,3)<>'pg_' AND n.nspname<>'information_schema'
                      AND CASE WHEN t.relkind IN ('r','p','v','m','f') THEN
                        (has_table_privilege(r.oid,t.oid,
                            'INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER,' ||
                            'SELECT WITH GRANT OPTION')
                         OR has_any_column_privilege(r.oid,t.oid,
                             'INSERT,UPDATE,REFERENCES,SELECT WITH GRANT OPTION'))
                        ELSE false END)
              AND NOT EXISTS(SELECT FROM pg_class t JOIN pg_namespace n ON n.oid=t.relnamespace
                    WHERE left(n.nspname,3)<>'pg_' AND n.nspname<>'information_schema'
                      AND CASE WHEN t.relkind='S' THEN has_sequence_privilege(r.oid,t.oid,
                          'USAGE,UPDATE,SELECT WITH GRANT OPTION') ELSE false END)
              AND NOT EXISTS(SELECT FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace
                    WHERE left(n.nspname,3)<>'pg_' AND n.nspname<>'information_schema'
                      AND p.prosecdef AND p.prorettype NOT IN
                          ('trigger'::regtype,'event_trigger'::regtype)
                      AND has_function_privilege(r.oid,p.oid,'EXECUTE'))
            FROM pg_roles r WHERE r.rolname='hookstride_backup'
        """)
        if cursor.fetchone() != (True,):
            raise CommandError("Existing backup role is not read-only isolated authority.")
    return True


def _verify_testing_untrusted_memberships(backup_default):
    if backup_default is None:
        return
    with connection.cursor() as cursor:
        cursor.execute("""
            SELECT EXISTS(SELECT FROM pg_roles r
                WHERE NOT r.rolsuper AND left(r.rolname,3)<>'pg_'
                  AND r.oid<>current_user::regrole::oid
                  AND NOT (%s AND r.rolname='hookstride_backup')
                  AND (pg_has_role(r.oid,current_user::regrole::oid,'MEMBER')
                    OR pg_has_role(r.oid,'pg_read_all_data'::regrole::oid,'MEMBER')
                    OR pg_has_role(r.oid,'pg_write_all_data'::regrole::oid,'MEMBER')))
        """, [backup_default])
        if cursor.fetchone() != (False,):
            raise CommandError("Untrusted role can assume Testing-table owner or broad data role.")


def _verify_testing_table_acl(backup_default):
    if backup_default is None:
        return
    _verify_testing_untrusted_memberships(backup_default)
    with connection.cursor() as cursor:
        cursor.execute("""
            SELECT t.relname,t.relowner=current_user::regrole::oid
            FROM pg_class t JOIN pg_namespace n ON n.oid=t.relnamespace
            WHERE n.nspname='public' AND t.relkind='r' AND t.relname=ANY(%s)
            ORDER BY t.relname
        """, [list(TESTING_TABLES)])
        if cursor.fetchall() != [(name, True) for name in sorted(TESTING_TABLES)]:
            raise CommandError("Reviewed dormant Testing-table ownership differs.")
        cursor.execute("""
            SELECT t.relname,
                CASE WHEN a.grantee=0 THEN 'PUBLIC' ELSE pg_get_userbyid(a.grantee) END,
                a.privilege_type,a.is_grantable,a.grantor=t.relowner
            FROM pg_class t JOIN pg_namespace n ON n.oid=t.relnamespace
            CROSS JOIN LATERAL aclexplode(coalesce(t.relacl,acldefault('r',t.relowner))) a
            WHERE n.nspname='public' AND t.relname=ANY(%s) AND a.grantee<>t.relowner
            ORDER BY 1,2,3,4,5
        """, [list(TESTING_TABLES)])
        expected = ([(name, "hookstride_backup", "SELECT", False, True)
                     for name in sorted(TESTING_TABLES)] if backup_default else [])
        if cursor.fetchall() != expected:
            raise CommandError("Reviewed dormant Testing-table ACL differs.")
        cursor.execute("""
            SELECT EXISTS(SELECT FROM pg_roles r CROSS JOIN pg_class t
                JOIN pg_namespace n ON n.oid=t.relnamespace
                WHERE n.nspname='public' AND t.relname=ANY(%s)
                  AND NOT r.rolsuper AND left(r.rolname,3)<>'pg_' AND r.oid<>t.relowner
                  AND NOT (%s AND r.rolname='hookstride_backup')
                  AND CASE WHEN t.relkind='r' THEN
                      (has_table_privilege(r.oid,t.oid,
                        'SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER')
                       OR has_any_column_privilege(r.oid,t.oid,'SELECT,INSERT,UPDATE,REFERENCES'))
                      ELSE false END)
              OR EXISTS(SELECT FROM pg_class t JOIN pg_namespace n ON n.oid=t.relnamespace
                  JOIN pg_attribute col ON col.attrelid=t.oid
                  CROSS JOIN LATERAL aclexplode(col.attacl) a
                  WHERE n.nspname='public' AND t.relname=ANY(%s)
                    AND col.attnum>0 AND NOT col.attisdropped AND a.grantee<>t.relowner)
        """, [list(TESTING_TABLES), backup_default, list(TESTING_TABLES)])
        if cursor.fetchone() != (False,):
            raise CommandError("Untrusted role can access dormant Testing tables.")


def fingerprint(database, result, reviewed=None, testing_backup_default=None):
    value = {"database": database, "migrations": result}
    if reviewed is not None:
        value["reviewed_manifest_sha256"] = manifest_digest(reviewed)
    if testing_backup_default is not None:
        value["testing_backup_default"] = testing_backup_default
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
            backup_default = _testing_backup_default(reviewed) if reviewed is not None else None
            _verify_testing_untrusted_memberships(backup_default)
            digest = fingerprint(database, result, reviewed, backup_default)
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
                if _testing_backup_default(reviewed) != backup_default:
                    raise CommandError("Reviewed Testing-table default grant changed.")
                _verify_testing_table_acl(backup_default)
            self.stdout.write(json.dumps({
                "database": database, "migrations": result, "plan_sha256": digest,
                "applied": approval is not None,
            }, sort_keys=True))
