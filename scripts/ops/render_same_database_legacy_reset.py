"""Exact 4552257 same-DB inventory/reset SQL renderer; never connects to DB.

Inventory is read-only. Reset output is a separate reviewed one-shot operator
action; rollback backup/restore and actual host writer fence are external
prerequisites, not authenticated merely by entering their hashes here.
"""

import argparse
import re
import sys

OLD_REVISION = "4552257e5bde3a27531fddf874589ad0f4b36532"
DATABASE = "hookstride"
OID = 16384
MIGRATION_SHA = "7865990bd129ca180e28ea928fe7ab4681e9f1640a557ccd8db1c20b3f3e6ac7"
TABLES = tuple(
    """
alerts_failurealertoutbox
alerts_failurealertpreference
alerts_failurealertratewindow
auth_group
auth_group_permissions
auth_permission
auth_user
auth_user_groups
auth_user_user_permissions
controlplane_accountmembership
controlplane_billingrecord
controlplane_billingrefund
controlplane_controltoken
controlplane_emailchallenge
controlplane_externalconsumeridentity
controlplane_oauthidentity
controlplane_projectsubscription
controlplane_subscriptionevent
controlplane_usermfa
controlplane_workspaceauditevent
controlplane_workspaceinvitation
django_admin_log
django_content_type
django_migrations
django_session
ingress_endpointdeliverycontract
ingress_eventdeliverysnapshot
ingress_eventroute
ingress_incomingdelivery
ingress_incomingmessage
ingress_incomingreceipt
ingress_incomingroutereceipt
ingress_incomingsource
ingress_localforwardingdelivery
ingress_localforwardingsession
ingress_referencebinding
ingress_referenceregistrationkey
support_supportactionapproval
support_supportannouncement
support_supportconversation
support_supportemailoutbox
support_supportmessage
support_supportticket
support_supportticketnote
webhooks_account
webhooks_apikey
webhooks_deliveryattempt
webhooks_endpoint
webhooks_event
webhooks_project
webhooks_usagemonthly
""".strip().split()
)
SEQUENCES = tuple(
    """
alerts_failurealertpreference_id_seq
alerts_failurealertratewindow_id_seq
auth_group_id_seq
auth_group_permissions_id_seq
auth_permission_id_seq
auth_user_groups_id_seq
auth_user_id_seq
auth_user_user_permissions_id_seq
controlplane_usermfa_id_seq
django_admin_log_id_seq
django_content_type_id_seq
django_migrations_id_seq
ingress_incomingdelivery_id_seq
ingress_incomingroutereceipt_id_seq
ingress_localforwardingdelivery_id_seq
support_supportemailoutbox_id_seq
support_supportticketnote_id_seq
webhooks_deliveryattempt_id_seq
webhooks_usagemonthly_id_seq
""".strip().split()
)
# Exact live legacy security profile observed by the owner before reset.
# These tables have ENABLE ROW LEVEL SECURITY, no FORCE, and no policies.
# Do not change their flags; the reset checks this complete name set twice.
RLS_TABLES = (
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
HASH = re.compile(r"[a-f0-9]{64}")
CONFIRM = "owner-approved-reset-only-exact-hookstride-test-tables-after-restored-backup"
FENCE = "owner-verified-all-old-ingress-writers-and-restarts-fenced"


def require(value):
    if not value:
        raise ValueError("Review-only same-database reset renderer refused")


def array(values):
    require(all(re.fullmatch(r"[a-z_][a-z0-9_]*", v) for v in values))
    return "ARRAY[" + ",".join("'" + v + "'" for v in values) + "]::text[]"


def required_hash(value):
    require(isinstance(value, str) and HASH.fullmatch(value) and value != "0" * 64)
    return value


# Guard is shared exactly by inventory and reset renderer.
SCOPE = """
    SELECT oid, datdba INTO actual_database_oid, database_owner
      FROM pg_catalog.pg_database WHERE datname=current_database();
    IF current_database() <> 'hookstride' OR actual_database_oid <> 16384
       OR pg_is_in_recovery() OR current_user <> session_user
       OR NOT EXISTS (SELECT FROM pg_catalog.pg_roles
                       WHERE rolname=current_user AND rolsuper) THEN
        RAISE EXCEPTION 'Unexpected old database or administrator';
    END IF;
    SELECT encode(sha256(convert_to(system_identifier::text,'UTF8')),'hex')
      INTO cluster_pin FROM pg_catalog.pg_control_system();

    SELECT coalesce(array_agg(c.relname::text ORDER BY c.relname::text COLLATE "C"),ARRAY[]::text[])
      INTO found_tables FROM pg_catalog.pg_class c JOIN pg_catalog.pg_namespace n
      ON n.oid=c.relnamespace WHERE n.nspname='public' AND c.relkind='r';
    SELECT coalesce(array_agg(c.relname::text ORDER BY c.relname::text COLLATE "C"),ARRAY[]::text[])
      INTO found_sequences FROM pg_catalog.pg_class c JOIN pg_catalog.pg_namespace n
      ON n.oid=c.relnamespace WHERE n.nspname='public' AND c.relkind='S';
    SELECT count(*) INTO other_relations FROM pg_catalog.pg_class c JOIN pg_catalog.pg_namespace n
      ON n.oid=c.relnamespace WHERE n.nspname='public' AND c.relkind NOT IN ('r','S','i');
    SELECT count(*) INTO owned_index_count FROM pg_catalog.pg_index i
      JOIN pg_catalog.pg_class c ON c.oid=i.indexrelid
      JOIN pg_catalog.pg_class t ON t.oid=i.indrelid
      WHERE c.relnamespace='public'::regnamespace AND c.relkind='i'
        AND t.relnamespace='public'::regnamespace AND t.relname::text=ANY(expected_tables);
    SELECT count(*) INTO total_index_count FROM pg_catalog.pg_class
      WHERE relnamespace='public'::regnamespace AND relkind='i';
    SELECT count(*) INTO bound_sequence_count FROM pg_catalog.pg_class s
      WHERE s.relnamespace='public'::regnamespace AND s.relkind='S'
        AND s.relname::text=ANY(expected_sequences)
        AND (SELECT count(*) FROM pg_catalog.pg_depend d JOIN pg_catalog.pg_class t
                 ON t.oid=d.refobjid
             WHERE d.classid='pg_class'::regclass AND d.objid=s.oid
               AND d.refclassid='pg_class'::regclass AND d.refobjsubid>0
               AND d.deptype IN ('a','i') AND t.relnamespace='public'::regnamespace
               AND t.relname::text=ANY(expected_tables))=1;
    SELECT count(DISTINCT relowner), min(relowner::bigint) INTO table_owner_count, app_owner
      FROM pg_catalog.pg_class WHERE relnamespace='public'::regnamespace AND relkind IN ('r','S');
    SELECT count(*) INTO other_schemas FROM pg_catalog.pg_namespace
      WHERE nspname NOT IN ('public','information_schema') AND left(nspname,3)<>'pg_';
    SELECT count(*) INTO public_routines FROM pg_catalog.pg_proc
      WHERE pronamespace='public'::regnamespace;
    SELECT count(*) INTO public_types FROM pg_catalog.pg_type
      WHERE typnamespace='public'::regnamespace;
    SELECT count(*) INTO expected_implicit_types FROM pg_catalog.pg_type typ
      LEFT JOIN pg_catalog.pg_class r ON r.oid=typ.typrelid
      LEFT JOIN pg_catalog.pg_type element ON element.oid=typ.typelem
      LEFT JOIN pg_catalog.pg_class er ON er.oid=element.typrelid
      WHERE typ.typnamespace='public'::regnamespace AND (
        (typ.typtype='c' AND r.relnamespace='public'::regnamespace
          AND r.relname::text=ANY(expected_tables))
        OR (typ.typtype='b' AND typ.typelem<>0 AND element.typtype='c'
          AND er.relnamespace='public'::regnamespace AND er.relname::text=ANY(expected_tables))
      );
    SELECT count(*) INTO extra_extensions FROM pg_catalog.pg_extension
      WHERE extname<>'plpgsql';
    SELECT count(*) INTO event_triggers FROM pg_catalog.pg_event_trigger;
    SELECT count(*) INTO user_triggers FROM pg_catalog.pg_trigger t JOIN pg_catalog.pg_class c
      ON c.oid=t.tgrelid WHERE c.relnamespace='public'::regnamespace AND NOT t.tgisinternal;
    IF EXISTS (SELECT FROM pg_catalog.pg_constraint q JOIN pg_catalog.pg_class c
        ON c.oid=q.conrelid WHERE c.relnamespace='public'::regnamespace AND q.contype='n'
        AND (NOT q.convalidated OR NOT q.conenforced OR q.connoinherit)) THEN
        RAISE EXCEPTION 'Unexpected unvalidated legacy nullability';
    END IF;
    SELECT count(*) INTO policies FROM pg_catalog.pg_policy p JOIN pg_catalog.pg_class c
      ON c.oid=p.polrelid WHERE c.relnamespace='public'::regnamespace;
    SELECT count(*) FILTER (WHERE relrowsecurity OR relforcerowsecurity),
           count(*) FILTER (WHERE relforcerowsecurity),
           coalesce(array_agg(relname::text ORDER BY relname::text COLLATE "C")
             FILTER (WHERE relrowsecurity AND NOT relforcerowsecurity),ARRAY[]::text[])
      INTO row_security_tables, forced_rls_tables, enabled_rls_tables
      FROM pg_catalog.pg_class WHERE relnamespace='public'::regnamespace AND relkind='r';
    SELECT count(*) INTO defaults_acl FROM pg_catalog.pg_default_acl
      WHERE defaclnamespace='public'::regnamespace;
    SELECT count(*) INTO explicit_relation_acl FROM pg_catalog.pg_class
      WHERE relnamespace='public'::regnamespace AND relkind IN ('r','S') AND relacl IS NOT NULL;
    IF 'django_migrations'=ANY(found_tables) THEN
        SELECT count(*), encode(sha256(convert_to(
            string_agg(app||':'||name,E'\\n' ORDER BY app COLLATE "C",name COLLATE "C"),
            'UTF8')),'hex') INTO migration_count,migration_sha FROM public.django_migrations;
    ELSE
        migration_count:=0; migration_sha:='';
    END IF;
    SELECT count(*) INTO go_roles FROM pg_catalog.pg_roles
      WHERE rolname IN ('hookstride_prod_go_api','hookstride_prod_go_worker',
                        'hookstride_prod_go_legacy','hookstride_prod_go_publisher');
    scope_ok := found_tables=expected_tables AND found_sequences=expected_sequences
      AND other_relations=0 AND owned_index_count=199 AND total_index_count=199
      AND bound_sequence_count=19 AND table_owner_count=1 AND other_schemas=0
      AND public_routines=0 AND public_types=102 AND expected_implicit_types=102
      AND extra_extensions=0 AND event_triggers=0 AND user_triggers=0
      AND policies=0 AND row_security_tables=27 AND forced_rls_tables=0
      AND enabled_rls_tables=expected_rls_tables
      AND migration_count=52 AND migration_sha=expected_migration_sha AND go_roles=0
      AND EXISTS (SELECT FROM pg_catalog.pg_roles WHERE oid=app_owner
                   AND NOT (rolsuper OR rolcreatedb OR rolcreaterole
                            OR rolbypassrls OR rolreplication));

    -- Exact metadata fingerprint; no customer rows, keys or ACL contents output.
    SELECT encode(sha256(convert_to(jsonb_build_object(
      'relations', (SELECT jsonb_agg(jsonb_build_array(
        c.relname,c.relkind,c.relowner,c.relacl::text,c.relrowsecurity,c.relforcerowsecurity)
        ORDER BY c.relname::text COLLATE "C") FROM pg_catalog.pg_class c
        WHERE c.relnamespace='public'::regnamespace),
      'columns', (SELECT jsonb_agg(jsonb_build_array(c.relname,a.attname,
        pg_catalog.format_type(a.atttypid,a.atttypmod),a.attnotnull,a.attidentity,a.attgenerated,
        pg_catalog.pg_get_expr(d.adbin,d.adrelid))
        ORDER BY c.relname::text COLLATE "C",a.attnum)
        FROM pg_catalog.pg_attribute a JOIN pg_catalog.pg_class c ON c.oid=a.attrelid
        LEFT JOIN pg_catalog.pg_attrdef d ON d.adrelid=a.attrelid AND d.adnum=a.attnum
        WHERE c.relnamespace='public'::regnamespace AND c.relkind='r'
          AND a.attnum>0 AND NOT a.attisdropped),
      'constraints',(SELECT jsonb_agg(jsonb_build_array(c.relname,q.conname,
        pg_catalog.pg_get_constraintdef(q.oid))
        ORDER BY c.relname::text COLLATE "C",q.conname::text COLLATE "C")
        FROM pg_catalog.pg_constraint q JOIN pg_catalog.pg_class c ON c.oid=q.conrelid
        WHERE c.relnamespace='public'::regnamespace AND q.contype <> 'n'),
      'indexes',(SELECT jsonb_agg(pg_catalog.pg_get_indexdef(c.oid)
        ORDER BY c.relname::text COLLATE "C") FROM pg_catalog.pg_class c
        WHERE c.relnamespace='public'::regnamespace AND c.relkind='i'),
      'schema_acl',(SELECT jsonb_build_array(n.nspowner,n.nspacl::text)
        FROM pg_catalog.pg_namespace n WHERE n.nspname='public'),
      'default_acl',(SELECT jsonb_agg(jsonb_build_array(
        a.defaclrole,a.defaclobjtype,a.defaclacl::text)
        ORDER BY a.defaclrole,a.defaclobjtype) FROM pg_catalog.pg_default_acl a
        WHERE a.defaclnamespace='public'::regnamespace),
      'database_acl',(SELECT jsonb_build_array(d.datdba,d.datacl::text)
        FROM pg_catalog.pg_database d WHERE d.oid=actual_database_oid),
      'migration_sha',migration_sha
    )::text,'UTF8')),'hex') INTO catalog_sha;
    PERFORM pg_catalog.pg_stat_clear_snapshot();
    SELECT count(*) INTO other_sessions FROM pg_catalog.pg_stat_activity
      WHERE datname=current_database() AND pid<>pg_backend_pid() AND backend_type='client backend';
    SELECT count(*) INTO prepared_xacts FROM pg_catalog.pg_prepared_xacts
      WHERE database=current_database();
    SELECT count(*) INTO subscriptions FROM pg_catalog.pg_subscription
      WHERE subdbid=actual_database_oid;
    SELECT count(*) INTO logical_slots FROM pg_catalog.pg_replication_slots
      WHERE database=current_database();
"""
# SQL statements below are generated from the fixed reviewed list only.
# No user-provided identifier is ever used for DDL.


def render(
    mode,
    *,
    cluster_pin=None,
    owner_oid=None,
    catalog_sha=None,
    backup_sha=None,
    proof_sha=None,
    confirm=None,
    fence=None,
):
    require(mode in {"inventory", "reset"})
    names = ",".join('public."' + t + '"' for t in TABLES)
    require(len(TABLES) == 51 and len(SEQUENCES) == 19)
    require(len(RLS_TABLES) == 27 and tuple(sorted(set(RLS_TABLES))) == RLS_TABLES
            and set(RLS_TABLES) <= set(TABLES))
    require(tuple(sorted(TABLES)) == TABLES and tuple(sorted(SEQUENCES)) == SEQUENCES)
    reset = mode == "reset"
    if reset:
        for value in (cluster_pin, catalog_sha, backup_sha, proof_sha):
            required_hash(value)
        require(type(owner_oid) is int and 0 < owner_oid < 2**32)
        require(confirm == CONFIRM and fence == FENCE)
    header = (
        "\\set ON_ERROR_STOP on\n"
        + (
            "BEGIN ISOLATION LEVEL READ COMMITTED;\n"
            if reset
            else "BEGIN ISOLATION LEVEL REPEATABLE READ, READ ONLY;\n"
        )
        + "SET LOCAL statement_timeout='60s';\nSET LOCAL lock_timeout='2s';\n"
        + "SET LOCAL search_path=pg_catalog,pg_temp;\nSET LOCAL row_security=off;\n"
    )
    declarations = f"""
DO $guard$
DECLARE
    expected_tables text[] := {array(TABLES)};
    expected_sequences text[] := {array(SEQUENCES)};
    expected_rls_tables text[] := {array(RLS_TABLES)};
    expected_migration_sha text := '{MIGRATION_SHA}';
    found_tables text[]; found_sequences text[];
    actual_database_oid oid; database_owner oid; app_owner bigint; cluster_pin text;
    other_relations bigint; owned_index_count bigint; total_index_count bigint;
    bound_sequence_count bigint; table_owner_count bigint; other_schemas bigint;
    public_routines bigint; public_types bigint; expected_implicit_types bigint;
    extra_extensions bigint; event_triggers bigint; user_triggers bigint; policies bigint;
    row_security_tables bigint; forced_rls_tables bigint; enabled_rls_tables text[];
    defaults_acl bigint; explicit_relation_acl bigint; migration_count bigint; migration_sha text;
    go_roles bigint; scope_ok boolean; catalog_sha text;
    other_sessions bigint; prepared_xacts bigint; subscriptions bigint; logical_slots bigint;
BEGIN
"""
    inventory_notice = """
    RAISE NOTICE 'HOOKSTRIDE_LEGACY_RESET_INVENTORY:%', jsonb_build_object(
      'database_oid',actual_database_oid,'database_owner_oid',database_owner,
      'app_object_owner_oid',app_owner,'cluster_pin_sha256',cluster_pin,'catalog_sha256',catalog_sha,
      'expected_scope_matches',scope_ok,'tables',cardinality(found_tables),
      'sequences',cardinality(found_sequences),'indexes',total_index_count,
      'bound_sequences',bound_sequence_count,'migration_count',migration_count,
      'migration_sha256',migration_sha,'other_user_schemas',other_schemas,
      'other_relations',other_relations,'public_routines',public_routines,
      'public_types',public_types,'expected_implicit_types',expected_implicit_types,
      'extra_extensions',extra_extensions,'event_triggers',event_triggers,'user_triggers',user_triggers,
      'policies',policies,'row_security_tables',row_security_tables,
      'forced_rls_tables',forced_rls_tables,'exact_rls_profile_matches',
        enabled_rls_tables=expected_rls_tables AND forced_rls_tables=0,
      'default_acl_count',defaults_acl,'explicit_relation_acl_count',explicit_relation_acl,
      'go_roles',go_roles,'other_client_sessions',other_sessions,
      'prepared_xacts',prepared_xacts,'subscriptions',subscriptions,'logical_slots',logical_slots,
      'db_bytes',pg_catalog.pg_database_size(current_database()),
      'authorizes_reset',false);
"""
    reset_guard = ""
    if reset:
        reset_guard = f"""
    IF scope_ok IS DISTINCT FROM true OR cluster_pin IS DISTINCT FROM '{cluster_pin}'
       OR catalog_sha IS DISTINCT FROM '{catalog_sha}'
       OR app_owner IS DISTINCT FROM {owner_oid} OR other_sessions<>0 OR prepared_xacts<>0
       OR subscriptions<>0 OR logical_slots<>0 THEN
        RAISE EXCEPTION 'Pinned scope, owner, catalog or stopped-writer prerequisites refused';
    END IF;
    -- All names are the exact historical app tables; RESTRICT refuses unknown
    -- dependencies, and owned indexes/sequences/types are removed atomically.
    EXECUTE 'LOCK TABLE {names} IN ACCESS EXCLUSIVE MODE';
    -- Repeat all metadata and session checks after acquiring exclusive locks.
    {SCOPE}
    IF scope_ok IS DISTINCT FROM true OR cluster_pin IS DISTINCT FROM '{cluster_pin}'
       OR catalog_sha IS DISTINCT FROM '{catalog_sha}'
       OR app_owner IS DISTINCT FROM {owner_oid} OR other_sessions<>0 OR prepared_xacts<>0
       OR subscriptions<>0 OR logical_slots<>0 THEN
        RAISE EXCEPTION 'Pinned reset scope changed under table lock';
    END IF;
    EXECUTE 'DROP TABLE {names} RESTRICT';
    IF EXISTS(SELECT FROM pg_catalog.pg_class WHERE relnamespace='public'::regnamespace)
       OR EXISTS(SELECT FROM pg_catalog.pg_type WHERE typnamespace='public'::regnamespace)
       OR EXISTS(SELECT FROM pg_catalog.pg_proc WHERE pronamespace='public'::regnamespace) THEN
        RAISE EXCEPTION 'Unexpected remaining public objects; rollback';
    END IF;
    RAISE NOTICE 'HOOKSTRIDE_TEST_SCHEMA_RESET_ONLY:%',jsonb_build_object(
       'database_oid',actual_database_oid,'old_revision','{OLD_REVISION}',
       'verified_scope_catalog_sha256',catalog_sha,'backup_sha256','{backup_sha}',
       'operator_restored_proof_sha256','{proof_sha}','app_tables_removed',51,
       'database_dropped',false,'deployment_authorized',false);
"""
    footer = "\nEND\n$guard$;\nCOMMIT;\n"
    return header + declarations + SCOPE + inventory_notice + reset_guard + footer


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=("inventory", "reset"), required=True)
    for name in ("cluster-pin", "catalog-sha", "backup-sha", "proof-sha", "confirm", "fence"):
        parser.add_argument("--" + name)
    parser.add_argument("--owner-oid", type=int)
    args = parser.parse_args()
    try:
        sys.stdout.write(render(**vars(args)))
    except ValueError:
        print("Same-database reset render refused. No SQL executed.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
