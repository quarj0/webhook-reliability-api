"""Apply exact, reviewed Go schema profiles with pinned runtime privileges."""

import hashlib
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError
from django.db import DatabaseError, connection, transaction

from scripts.ops.production_go_forward_manifest import (
    ROLES,
    decode,
    digest,
    require,
    source_bytes,
    validate,
)

API_ROLE = "hookstride_prod_go_api"
ROLE_NAMES = (API_ROLE, "hookstride_prod_go_worker", "hookstride_prod_go_publisher",
              "hookstride_prod_go_legacy")
LEGACY = frozenset({
    "hookstride_data.api_event_details(bytea,uuid[])",
    "hookstride_data.api_event_list(bytea,text,text,text,text,text,text,integer,timestamptz,timestamptz,bigint,bigint,boolean,text,text)",
    "hookstride_data.api_event_stats(bytea)",
    "hookstride_data.api_admission_project(bytea,text)",
    "hookstride_data.api_accept_events(bytea,text,bytea,jsonb,uuid,boolean)",
    "hookstride_data.api_take_admission(bytea,text,uuid)",
    "hookstride_data.api_inbound_source(uuid)",
    "hookstride_data.api_accept_inbound(uuid,uuid,bytea,jsonb)",
    "hookstride_data.api_take_source_admission(uuid,uuid,uuid,bytea)",
    "hookstride_data.api_delivery_preview(bytea,uuid)",
    "hookstride_data.api_destination_health(bytea,uuid,integer)",
    "hookstride_data.api_recovery_notices(bytea,bigint,integer)",
    "hookstride_data.api_delivery_metrics(bytea,integer)",
})
NEW_DEFINERS = (
    "hookstride_data.api_event_details_v2(bytea,uuid[])",
    "hookstride_data.api_event_list_v2(bytea,text,text,text,text,text,text,integer,timestamptz,timestamptz,bigint,bigint,boolean,text,text)",
    "hookstride_data.api_delivery_security_posture(bytea,uuid,uuid)",
)

# Candidate-owned *code-reviewed* exact profile, separate from the host
# authority envelope. A future reviewed candidate changes this allowlist;
# unknown profile strings or source never gain an execution path.
PROFILE = "dormant-timing-posture-v1"
ROLE_PROFILE = "exact-restricted-runtime-v1"
FILES = (
    {
        "path": "dataplane/production_timing_history_v2_draft.sql",
        "blob_sha": "8e213a9d1a8d58f588265d336680633ae5fb42e7",
        "source_sha256": "34f25796dea7da50f9497750d8284be1d0e77601be875658d1cae1cd4be6ae85",
    },
    {
        "path": "dataplane/production_delivery_security_posture_draft.sql",
        "blob_sha": "d8491ff4111a0e5d65bdb87af0d837590060f5c0",
        "source_sha256": "f93ece127c97a1c2383d45ca650b99ab99ee927429fb26cde11f52d8bb957805",
    },
)

DASHBOARD_PROFILE = "restricted-dashboard-reads-v3"
DASHBOARD_API = frozenset({
    "hookstride_data.api_actionable_dead_letters_v3(bytea,uuid,integer,bigint)",
    "hookstride_data.api_advanced_analytics_v3(bytea,uuid,text)",
    "hookstride_data.api_dashboard_metrics_v3(bytea,uuid,integer)",
    "hookstride_data.api_dashboard_read_receipt_v3(bytea,uuid,integer,jsonb)",
    "hookstride_data.api_dashboard_security_posture_v3(bytea,uuid,uuid)",
    "hookstride_data.api_workspace_allowance_v3(bytea,uuid,uuid,uuid,bigint,uuid,uuid)",
})
DASHBOARD_INTERNAL = (
    "hookstride_data.dashboard_read_scope_v3(bytea,uuid)",
    "hookstride_data.dashboard_analytics_authority_v3(bytea,uuid)",
)
DASHBOARD_FILES = (
    {
        "path": "dataplane/production_dashboard_reads_v3_draft.sql",
        "blob_sha": "3ebf718316e86803137c6b49fb3f223472036efb",
        "source_sha256": "1dc64ccafe43c40b2bc0f141f50f5b82b1f4bd0c428d5a5a8c6b420c1ddf6331",
    },
    {
        "path": "dataplane/production_dashboard_reads_v3_activation.sql",
        "blob_sha": "1895c7992b43fcfccbc412ad87d4daa4bd904caf",
        "source_sha256": "6fecf74a6721498b063a9d78e2fbf5baf6e5739bcd56fcdbd8bfebe9d261d2b6",
    },
)


REPLAY_PROFILE = "restricted-dashboard-replay-v1"
REPLAY_API = frozenset({
    "hookstride_data.api_dashboard_replay(bytea,uuid,uuid,uuid,boolean,uuid,uuid)",
})
REPLAY_FILES = (
    {
        "path": "dataplane/production_dashboard_replay.sql",
        "blob_sha": "66d0e0366eaa8b0858c8e88ffd462775665a1b27",
        "source_sha256": "c0975e9b411bcbea49b6678d25af2ddbfa3346ecbef1128dc894a26184372b5a",
    },
)


def profile_contract(profile=PROFILE):
    before = LEGACY
    if profile == PROFILE:
        files = FILES
        after = LEGACY
        behavior = "dormant-no-new-definer-grants"
    elif profile == DASHBOARD_PROFILE:
        files = DASHBOARD_FILES
        after = LEGACY | DASHBOARD_API
        behavior = "exact-new-read-only-definers-no-direct-data-grants"
    elif profile == REPLAY_PROFILE:
        files = REPLAY_FILES
        before = LEGACY | DASHBOARD_API
        after = before | REPLAY_API
        behavior = "scoped-dashboard-replay-execute-only"
    else:
        raise ValueError("Unknown reviewed Go forward profile")
    return {
        "profile": profile, "role_profile": ROLE_PROFILE, "runtime_roles": ROLES,
        "api_before": sorted(before), "api_after": sorted(after),
        "files": list(files), "behavior": behavior,
    }


def validate_profile(manifest):
    validate(manifest)
    contract = profile_contract(manifest["profile"])
    require(all(manifest[key] == contract[key] for key in (
        "profile", "role_profile", "runtime_roles", "api_before", "api_after", "files",
    )) and manifest["semantic_contract_sha256"] == digest(contract),
            "Candidate does not implement this exact reviewed Go forward profile")
    return manifest


# Stable semantic catalog, not row data, OIDs, credentials or tenant values.
# Compare all objects in the Go schema; normalize the schema owner's name only
# so an isolated reviewed bootstrap can prove the same exact definitions.
CATALOG_QUERIES = (
    """SELECT n.nspname,n.nspowner=(SELECT relowner FROM pg_class
          WHERE oid='hookstride_data.projects'::regclass),r.rolname,
        has_schema_privilege(r.oid,n.oid,'USAGE'),has_schema_privilege(r.oid,n.oid,'CREATE')
        FROM pg_namespace n CROSS JOIN pg_roles r
        WHERE n.nspname IN ('hookstride_data','public') AND r.rolname=ANY(%s)
        ORDER BY n.nspname COLLATE "C",r.rolname COLLATE "C" """,
    """SELECT c.relname,p.polname,p.polcmd,p.polpermissive,
        ARRAY(SELECT CASE WHEN role_id=0 THEN 'PUBLIC' ELSE pg_get_userbyid(role_id) END
              FROM unnest(p.polroles) role_id ORDER BY 1),
        coalesce(pg_get_expr(p.polqual,p.polrelid),''),
        coalesce(pg_get_expr(p.polwithcheck,p.polrelid),'')
        FROM pg_policy p JOIN pg_class c ON c.oid=p.polrelid
        JOIN pg_namespace n ON n.oid=c.relnamespace
        WHERE n.nspname='hookstride_data'
        ORDER BY c.relname COLLATE "C",p.polname COLLATE "C" """,
    """SELECT c.relname,pg_get_viewdef(c.oid)
        FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
        WHERE n.nspname='hookstride_data' AND c.relkind IN ('v','m')
        ORDER BY c.relname COLLATE "C" """,
    """SELECT r.rolname,c.relname,format_type(s.seqtypid,NULL),s.seqstart,s.seqincrement,
        s.seqmax,s.seqmin,s.seqcache,s.seqcycle,
        has_sequence_privilege(r.oid,c.oid,'USAGE'),has_sequence_privilege(r.oid,c.oid,'SELECT'),
        has_sequence_privilege(r.oid,c.oid,'UPDATE')
        FROM pg_roles r CROSS JOIN pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
        JOIN pg_sequence s ON s.seqrelid=c.oid
        WHERE n.nspname='hookstride_data' AND r.rolname=ANY(%s)
        ORDER BY r.rolname COLLATE "C",c.relname COLLATE "C" """,
    # Normalize owner's ACL identity, never erase another role's grants or
    # grant option. Effective privileges alone lose explicit ACL provenance.
    """WITH owner AS (SELECT relowner AS oid FROM pg_class
          WHERE oid='hookstride_data.projects'::regclass),
      acl AS (
        SELECT 'schema'::text AS kind,n.nspname::text AS identity,a.*
        FROM pg_namespace n CROSS JOIN LATERAL aclexplode(n.nspacl) a
        WHERE n.nspname IN ('hookstride_data','public')
        UNION ALL
        SELECT 'relation',c.relname::text,a.* FROM pg_class c
        JOIN pg_namespace n ON n.oid=c.relnamespace
        CROSS JOIN LATERAL aclexplode(c.relacl) a WHERE n.nspname='hookstride_data'
        UNION ALL
        SELECT 'column',c.relname::text||'.'||col.attname::text,a.* FROM pg_class c
        JOIN pg_namespace n ON n.oid=c.relnamespace
        JOIN pg_attribute col ON col.attrelid=c.oid
        CROSS JOIN LATERAL aclexplode(col.attacl) a
        WHERE n.nspname='hookstride_data' AND col.attnum>0 AND NOT col.attisdropped
        UNION ALL
        SELECT 'function',p.oid::regprocedure::text,a.* FROM pg_proc p
        JOIN pg_namespace n ON n.oid=p.pronamespace
        CROSS JOIN LATERAL aclexplode(coalesce(p.proacl,acldefault('f',p.proowner))) a
        WHERE n.nspname='hookstride_data'
      )
      SELECT kind,identity,
        CASE WHEN grantee=0 THEN 'PUBLIC' WHEN grantee=owner.oid THEN '<owner>'
             ELSE pg_get_userbyid(grantee) END AS recipient,
        CASE WHEN grantor=owner.oid THEN '<owner>' ELSE pg_get_userbyid(grantor) END AS issuer,
        privilege_type,is_grantable FROM acl CROSS JOIN owner
      ORDER BY kind COLLATE "C",identity COLLATE "C",recipient,issuer,
               privilege_type,is_grantable""",
    """SELECT c.relname,c.relkind,c.relrowsecurity,c.relforcerowsecurity,
        c.relowner=(SELECT relowner FROM pg_class WHERE oid='hookstride_data.projects'::regclass)
        FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
        WHERE n.nspname='hookstride_data' ORDER BY c.relname COLLATE "C",c.relkind""",
    """SELECT c.relname,a.attnum,a.attname,format_type(a.atttypid,a.atttypmod),a.attnotnull,
        a.attidentity,a.attgenerated,coalesce(pg_get_expr(d.adbin,d.adrelid),'')
        FROM pg_attribute a JOIN pg_class c ON c.oid=a.attrelid
        JOIN pg_namespace n ON n.oid=c.relnamespace
        LEFT JOIN pg_attrdef d ON d.adrelid=c.oid AND d.adnum=a.attnum
        WHERE n.nspname='hookstride_data' AND a.attnum>0 AND NOT a.attisdropped
        ORDER BY c.relname COLLATE "C",a.attnum""",
    """SELECT c.relname,x.conname,x.contype,x.convalidated,pg_get_constraintdef(x.oid)
        FROM pg_constraint x JOIN pg_class c ON c.oid=x.conrelid
        JOIN pg_namespace n ON n.oid=c.relnamespace
        WHERE n.nspname='hookstride_data'
        ORDER BY c.relname COLLATE "C",x.conname COLLATE "C" """,
    """SELECT c.relname,pg_get_indexdef(c.oid),i.indisvalid,i.indisready
        FROM pg_index i JOIN pg_class c ON c.oid=i.indexrelid
        JOIN pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname='hookstride_data'
        ORDER BY c.relname COLLATE "C" """,
    """SELECT c.relname,t.tgname,t.tgenabled,pg_get_triggerdef(t.oid)
        FROM pg_trigger t JOIN pg_class c ON c.oid=t.tgrelid
        JOIN pg_namespace n ON n.oid=c.relnamespace
        WHERE n.nspname='hookstride_data' AND NOT t.tgisinternal
        ORDER BY c.relname COLLATE "C",t.tgname COLLATE "C" """,
    """SELECT p.oid::regprocedure::text,pg_get_functiondef(p.oid),p.prosecdef,
        p.proowner=(SELECT relowner FROM pg_class WHERE oid='hookstride_data.projects'::regclass)
        FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace
        WHERE n.nspname='hookstride_data' AND p.prokind='f'
        ORDER BY p.oid::regprocedure::text COLLATE "C" """,
    """SELECT r.rolname,c.relname,c.relkind,
        has_table_privilege(r.oid,c.oid,'SELECT'),has_table_privilege(r.oid,c.oid,'INSERT'),
        has_table_privilege(r.oid,c.oid,'UPDATE'),has_table_privilege(r.oid,c.oid,'DELETE'),
        has_table_privilege(r.oid,c.oid,'TRUNCATE'),
        has_table_privilege(r.oid,c.oid,'REFERENCES'),has_table_privilege(r.oid,c.oid,'TRIGGER')
        FROM pg_roles r CROSS JOIN pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
        WHERE r.rolname=ANY(%s) AND n.nspname='hookstride_data'
          AND c.relkind IN ('r','p','v','m','f')
        ORDER BY r.rolname COLLATE "C",c.relname COLLATE "C" """,
    """SELECT r.rolname,c.relname,a.attname,
        has_column_privilege(r.oid,c.oid,a.attnum,'SELECT'),
        has_column_privilege(r.oid,c.oid,a.attnum,'INSERT'),
        has_column_privilege(r.oid,c.oid,a.attnum,'UPDATE'),
        has_column_privilege(r.oid,c.oid,a.attnum,'REFERENCES')
        FROM pg_roles r CROSS JOIN pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
        JOIN pg_attribute a ON a.attrelid=c.oid
        WHERE r.rolname=ANY(%s) AND n.nspname='hookstride_data'
          AND c.relkind IN ('r','p','v','m','f') AND a.attnum>0 AND NOT a.attisdropped
        ORDER BY r.rolname COLLATE "C",c.relname COLLATE "C",a.attnum""",
    """SELECT r.rolname,p.oid::regprocedure::text,
        has_function_privilege(r.oid,p.oid,'EXECUTE'),
        EXISTS(SELECT FROM aclexplode(coalesce(p.proacl,acldefault('f',p.proowner))) a
           WHERE a.grantee=0 AND a.privilege_type='EXECUTE')
        FROM pg_roles r CROSS JOIN pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace
        WHERE r.rolname=ANY(%s) AND n.nspname='hookstride_data'
        ORDER BY r.rolname COLLATE "C",p.oid::regprocedure::text COLLATE "C" """,
)


def catalog_digest(cursor):
    cursor.execute("SET LOCAL search_path=pg_catalog")
    state = []
    for query in CATALOG_QUERIES:
        if "%s" in query:
            cursor.execute(query, [list(ROLE_NAMES)])
        else:
            cursor.execute(query)
        state.append(cursor.fetchall())
    return digest(state)


def verify_legacy_inventory(cursor, expected_api=LEGACY):
    require(expected_api in (LEGACY, LEGACY | DASHBOARD_API, LEGACY | DASHBOARD_API | REPLAY_API),
            "Unknown reviewed API authority inventory")
    # Metadata check uses the actual role, not the schema owner's authority.
    # Runtime controller separately requires live old API/worker health.
    cursor.execute("""SELECT r.rolname FROM pg_roles r WHERE r.rolname=ANY(%s)
      AND r.rolcanlogin AND NOT (r.rolsuper OR r.rolcreaterole OR r.rolcreatedb
            OR r.rolreplication OR r.rolbypassrls OR r.rolinherit)
      AND NOT EXISTS(SELECT FROM pg_auth_members m WHERE m.member=r.oid)
      AND NOT EXISTS(SELECT FROM pg_auth_members m JOIN pg_roles giver ON giver.oid=m.member
          WHERE m.roleid=r.oid AND (m.inherit_option OR m.set_option OR NOT m.admin_option
             OR NOT (giver.rolsuper OR giver.rolcreaterole)))
      AND NOT EXISTS(SELECT FROM pg_db_role_setting st WHERE st.setrole=r.oid)
      AND NOT has_schema_privilege(r.oid,'hookstride_data','CREATE')
      AND NOT has_schema_privilege(r.oid,'public','CREATE')
      ORDER BY r.rolname""", [list(ROLE_NAMES)])
    require({row[0] for row in cursor.fetchall()} == set(ROLE_NAMES),
            "Go runtime role identity/authority changed")
    expected_oids = set()
    for signature in expected_api:
        cursor.execute("SELECT to_regprocedure(%s)::oid", [signature])
        oid = cursor.fetchone()[0]
        require(oid is not None, "Legacy API routine missing")
        expected_oids.add(oid)
    cursor.execute("""SELECT p.oid,
        p.proowner=(SELECT relowner FROM pg_class WHERE oid='hookstride_data.projects'::regclass)
        AND coalesce(p.proconfig @> ARRAY['search_path=pg_catalog'],false)
        AND NOT has_function_privilege('hookstride_prod_go_api',p.oid,'EXECUTE WITH GRANT OPTION')
        AND NOT EXISTS(SELECT FROM aclexplode(coalesce(p.proacl,acldefault('f',p.proowner))) a
            WHERE a.grantee=0 AND a.privilege_type='EXECUTE')
        FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace
        WHERE n.nspname='hookstride_data' AND p.prosecdef
          AND has_function_privilege('hookstride_prod_go_api',p.oid,'EXECUTE')""")
    rows = cursor.fetchall()
    require({row[0] for row in rows} == expected_oids and all(row[1] for row in rows),
            "Exact execute-only API inventory changed")
    cursor.execute("""SELECT NOT has_schema_privilege(
       'hookstride_prod_go_api','hookstride_data','CREATE')
      AND NOT has_schema_privilege('hookstride_prod_go_api','public','CREATE')
      AND NOT EXISTS(SELECT FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
      WHERE n.nspname IN ('hookstride_data','public') AND c.relkind IN ('r','p','v','m','f')
      AND (has_table_privilege('hookstride_prod_go_api',c.oid,
            'SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER')
       OR has_any_column_privilege('hookstride_prod_go_api',c.oid,'INSERT,UPDATE,REFERENCES')
       OR (c.oid<>to_regclass('hookstride_data.workspace_escrow_authority')
           AND has_any_column_privilege('hookstride_prod_go_api',c.oid,'SELECT'))))
      AND has_column_privilege('hookstride_prod_go_api',
          'hookstride_data.workspace_escrow_authority','id','SELECT')
      AND has_column_privilege('hookstride_prod_go_api',
          'hookstride_data.workspace_escrow_authority','singleton','SELECT')""")
    require(cursor.fetchone() == (True,), "Go API direct table privilege drift")
    dormant = (DASHBOARD_API | REPLAY_API) - expected_api
    for signature in (*NEW_DEFINERS, *DASHBOARD_INTERNAL, *dormant):
        cursor.execute("""SELECT coalesce(bool_and(NOT has_function_privilege(r.oid,p.oid,'EXECUTE')
            AND NOT EXISTS(SELECT FROM aclexplode(coalesce(p.proacl,acldefault('f',p.proowner))) a
              WHERE a.grantee=0 AND a.privilege_type='EXECUTE')),true)
            FROM pg_roles r CROSS JOIN pg_proc p WHERE r.rolname=ANY(%s)
            AND p.oid=to_regprocedure(%s)""", [list(ROLE_NAMES), signature])
        require(cursor.fetchone() == (True,), "Dormant new API authority is already granted")
    if expected_api >= DASHBOARD_API:
        cursor.execute("""SELECT count(*) FROM pg_roles r WHERE r.rolname=ANY(%s)
            AND (r.rolvaliduntil IS NULL OR r.rolvaliduntil>statement_timestamp())""",
            [list(ROLE_NAMES)])
        require(cursor.fetchone() == (len(ROLE_NAMES),), "Expired runtime role")
        for signature in expected_api - LEGACY:
            cursor.execute("""SELECT NOT EXISTS(SELECT FROM pg_roles r CROSS JOIN pg_proc p
                WHERE r.rolname=ANY(%s) AND p.oid=to_regprocedure(%s)
                  AND has_function_privilege(r.oid,p.oid,'EXECUTE'))""",
                [[role for role in ROLE_NAMES if role != API_ROLE], signature])
            require(cursor.fetchone() == (True,), "Unexpected dashboard definer role")



def inspect(cursor, manifest):
    validate_profile(manifest)
    cursor.execute("SET LOCAL search_path=pg_catalog")
    cursor.execute("""SELECT current_database(),id::text,
        session_user=current_user AND current_user=pg_get_userbyid(
            (SELECT relowner FROM pg_class WHERE oid='hookstride_data.projects'::regclass))
        FROM hookstride_data.workspace_escrow_authority WHERE singleton""")
    require(cursor.fetchall() == [(manifest["database"], manifest["target_id"], True)],
            "Go schema database/target/owner identity refused")
    current = catalog_digest(cursor)
    require(current in (manifest["pre_catalog_sha256"], manifest["post_catalog_sha256"]),
            "Go forward catalog is neither reviewed pre-state nor reviewed post-state")
    phase = "api_after" if current == manifest["post_catalog_sha256"] else "api_before"
    verify_legacy_inventory(cursor, frozenset(manifest[phase]))
    if manifest["profile"] in (DASHBOARD_PROFILE, REPLAY_PROFILE):
        cursor.execute("""SELECT count(*) FROM pg_roles r WHERE r.rolname=ANY(%s)
            AND (r.rolvaliduntil IS NULL OR r.rolvaliduntil>statement_timestamp())""",
            [list(ROLE_NAMES)])
        require(cursor.fetchone() == (len(ROLE_NAMES),), "Expired reviewed runtime role")
    return {"database": manifest["database"], "target_id": manifest["target_id"],
            "catalog_sha256": current, "manifest_sha256": digest(manifest),
            "state": "installed" if current == manifest["post_catalog_sha256"] else "pending"}


def apply_exact(cursor, manifest, statements):
    validate_profile(manifest)
    files = profile_contract(manifest["profile"])["files"]
    require(type(statements) is list and len(statements)==len(files)
            and all(type(statement) is str
                    and hashlib.sha256(statement.encode()).hexdigest()==entry['source_sha256']
                    for statement, entry in zip(statements, files, strict=True)),
            "Exact candidate Go SQL bytes refused")
    # Called only inside one transaction. Serialize DDL and exact worker table
    # locks; a busy table fails closed via bounded timeout, never kills work.
    cursor.execute("SET LOCAL lock_timeout='3s'")
    cursor.execute("SET LOCAL statement_timeout='45s'")
    cursor.execute("SELECT pg_advisory_xact_lock(hashtextextended('hookstride-go-forward',0))")
    if manifest["profile"] == PROFILE:
        cursor.execute("LOCK TABLE hookstride_data.delivery_attempts IN ACCESS EXCLUSIVE MODE")
    report = inspect(cursor, manifest)
    if report["state"] == "installed":
        return report
    for statement in statements:
        cursor.execute(statement)
    report = inspect(cursor, manifest)
    require(report["state"] == "installed", "Go forward post catalog differs from review")
    return report


def require_verified_postgres_tls(raw, cursor):
    # psycopg 3 ConnectionInfo.get_parameters() is the effective libpq
    # connection configuration; never print it or the connection string.
    require(raw.info.get_parameters().get("sslmode") == "verify-full",
            "Verified TLS PostgreSQL connection required")
    cursor.execute("SELECT ssl FROM pg_catalog.pg_stat_ssl WHERE pid=pg_backend_pid()")
    require(cursor.fetchone() == (True,), "Verified TLS PostgreSQL connection required")


class Command(BaseCommand):
    help = "Inspect or apply only an exact owner-reviewed Go forward profile."

    def add_arguments(self, parser):
        parser.add_argument("--manifest-json", required=True)
        parser.add_argument("--apply-manifest")

    def handle(self, **options):
        from json import dumps

        try:
            manifest = validate_profile(decode(options["manifest_json"]))
            root = Path(__file__).resolve().parents[4]
            source_bytes(root, manifest["candidate_command"], command=True)
            statements = [source_bytes(root, entry) for entry in manifest["files"]]
            connection.ensure_connection()
            require(connection.vendor == "postgresql",
                    "Verified TLS PostgreSQL connection required")
            with transaction.atomic(), connection.cursor() as cursor:
                if options["apply_manifest"] is None:
                    cursor.execute("SET TRANSACTION READ ONLY")
                    cursor.execute("SET LOCAL statement_timeout='15s'")
                require_verified_postgres_tls(connection.connection, cursor)
                if options["apply_manifest"] is None:
                    result = inspect(cursor, manifest)
                else:
                    require(options["apply_manifest"] == digest(manifest),
                            "Go forward apply manifest changed")
                    result = apply_exact(cursor, manifest, statements)
        except (OSError, ValueError, TypeError, AttributeError, DatabaseError) as exc:
            raise CommandError("Reviewed Go forward schema refused.") from exc
        self.stdout.write(dumps(result, sort_keys=True, separators=(",", ":")))
