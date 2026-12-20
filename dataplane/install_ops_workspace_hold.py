"""Forward-only Go workspace hold expansion; never called by runtime startup."""

import argparse
import hashlib
import json
import os
from dataclasses import dataclass
from ipaddress import ip_address
from pathlib import Path
from uuid import UUID

import psycopg
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict
from psycopg.pq import TransactionStatus

ROOT = Path(__file__).resolve().parent
LAYERS = (
    "ops_delivery_hold_projection_draft.sql",
    "ops_destination_hold_draft.sql",
    "ops_workspace_hold_draft.sql",
)
FLEET_PUBLISHER = "hookstride_prod_go_publisher"
WORKER = "hookstride_prod_go_worker"
ENTRY_SIGNATURE = "uuid,uuid,uuid[],uuid,bigint,bigint,uuid,bigint,boolean,uuid,timestamptz"
INNER = f"hookstride_data.workspace_ops_hold_publish({ENTRY_SIGNATURE})"
ENTRY = f"hookstride_data.workspace_ops_hold_publish_v1({ENTRY_SIGNATURE})"
CANDIDATE = "hookstride_data.destination_ops_pause_allows_candidate(uuid,uuid)"


class ExpansionRefused(Exception):
    pass


@dataclass(frozen=True)
class ApprovedEndpoint:
    system_id: str
    server_address: str
    server_port: int
    publisher_oid: int


def endpoint_fingerprint(cursor, conn, pin):
    cursor.execute(
        """SELECT system_identifier::text,host(inet_server_addr()),
                  inet_server_port(),pg_is_in_recovery()
            FROM pg_catalog.pg_control_system()"""
    )
    row = cursor.fetchone()
    if row != (pin.system_id, pin.server_address, pin.server_port, False):
        raise ExpansionRefused("Wrong physical cluster, server address, or writable primary.")
    if not conn.info.host or not conn.info.port:
        raise ExpansionRefused("Expected an explicit connected PostgreSQL endpoint.")
    return [str(conn.info.host), conn.info.port, *row[:3]]


def baseline_fingerprint(cursor, role, pin):
    cursor.execute(
        """WITH roles AS (
               SELECT oid, rolname, rolcanlogin, rolinherit, rolsuper, rolcreaterole,
                      rolcreatedb, rolreplication, rolbypassrls
               FROM pg_roles WHERE rolname IN (%s,%s,%s)
           ), guards AS (
               SELECT c.relname,t.tgname,t.tgenabled,pg_get_triggerdef(t.oid,false) AS body
               FROM pg_trigger t JOIN pg_class c ON c.oid=t.tgrelid
               JOIN pg_namespace n ON n.oid=c.relnamespace
               WHERE n.nspname='hookstride_data' AND (c.relname,t.tgname) IN (
                   ('projects','projects_delivery_authority_guard'),
                   ('delivery_outbox','outbox_delivery_claim_login'),
                   ('destination_permits','permits_delivery_login')
               ) AND t.tgenabled IN ('O','A')
           )
           SELECT to_regrole(%s)::oid, session_user::regrole::oid,
                  (SELECT jsonb_agg(to_jsonb(r) ORDER BY r.rolname) FROM roles r),
                  (SELECT jsonb_agg(to_jsonb(g) ORDER BY g.tgname) FROM guards g),
                  pg_get_functiondef(to_regprocedure(
                      'hookstride_data.verify_production_publisher(uuid)'
                  ))""",
        (role, FLEET_PUBLISHER, WORKER, role),
    )
    publisher_oid, owner_oid, roles, guards, verifier = cursor.fetchone()
    if (
        publisher_oid != pin.publisher_oid or not owner_oid or len(roles or []) != 3
        or len(guards or []) != 3 or not verifier
    ):
        raise ExpansionRefused("Unapproved publisher OID or unverified fleet baseline.")
    return hashlib.sha256(json.dumps(
        [publisher_oid, owner_oid, roles, guards, verifier], sort_keys=True
    ).encode()).hexdigest()


def release():
    parts = []
    for name in LAYERS:
        source = (ROOT / name).read_text()
        before, begin, rest = source.partition("\nBEGIN;\n")
        body, commit, after = rest.rpartition("\nCOMMIT;")
        if not begin or not commit or after.strip() or any(
            line.strip() and not line.startswith("--") for line in before.splitlines()
        ):
            raise ExpansionRefused("Unexpected Ops schema transaction layout.")
        if name == LAYERS[-1]:
            # The draft uses its rehearsal publisher. The commissioned
            # installer preserves the refresh role binding and grants only
            # the qualification wrapper to an independent login.
            demo = "p.delivery_publisher_login=session_user::regrole::oid"
            live = (
                f"p.delivery_publisher_login=to_regrole('{FLEET_PUBLISHER}')::oid\n"
                "      AND EXISTS (SELECT FROM hookstride_data.ops_workspace_hold_release r\n"
                "          WHERE r.version=1 AND r.target=target_id "
                "AND r.publisher=session_user::regrole::oid)"
            )
            if body.count(demo) != 1:
                raise ExpansionRefused("Unexpected workspace publisher contract.")
            body = body.replace(demo, live)
        parts.append(body)
    parts.append((ROOT / "ops_workspace_hold_release_v1.sql").read_text())
    fingerprint = hashlib.sha256(
        ("\n".join(parts)).encode() + Path(__file__).read_bytes()
    ).hexdigest()
    marker = "@@OPS_WORKSPACE_SOURCE_SHA256@@"
    if parts[-1].count(marker) != 1:
        raise ExpansionRefused("Expected a single workspace release qualification marker.")
    parts[-1] = parts[-1].replace(marker, fingerprint)
    return parts, fingerprint


def baseline(cursor, database, target, role):
    cursor.execute(
        """SELECT current_database()=%s AND current_user=session_user
             AND current_setting('transaction_isolation')='read committed'
             AND current_setting('session_replication_role')='origin'
             AND to_regprocedure('hookstride_data.verify_production_publisher(uuid)') IS NOT NULL
             AND (SELECT id=%s FROM hookstride_data.workspace_escrow_authority WHERE singleton)
             AND (SELECT bool_and(c.relowner=session_user::regrole::oid) AND count(*)=4
                  FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
                  WHERE n.nspname='hookstride_data' AND c.relname IN (
                      'projects','events','delivery_outbox','destination_permits'
                  ))
             AND to_regrole(%s) IS NOT NULL AND to_regrole(%s) IS NOT NULL
             AND EXISTS (SELECT FROM pg_roles r
                 WHERE r.rolname=%s AND r.rolcanlogin AND NOT (
                     r.rolsuper OR r.rolcreaterole OR r.rolcreatedb OR r.rolinherit
                     OR r.rolreplication OR r.rolbypassrls
                 ) AND r.rolname <> session_user
                   AND r.rolname NOT IN (%s,%s,'hookstride_prod_go_api','hookstride_prod_go_legacy')
                   AND NOT EXISTS (SELECT FROM pg_auth_members m
                       WHERE m.member=r.oid OR m.roleid=r.oid))""",
        (database, target, FLEET_PUBLISHER, WORKER, role, FLEET_PUBLISHER, WORKER),
    )
    if cursor.fetchone() != (True,):
        raise ExpansionRefused("Wrong database, target, owner, or independent Ops role.")
    cursor.execute(
        """SELECT NOT EXISTS (
               SELECT FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
               WHERE n.nspname='hookstride_data' AND c.relkind IN ('r','p')
               AND has_table_privilege(
                   %s,c.oid,'SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER'
               )
            ) AND NOT has_schema_privilege(%s,'hookstride_data','CREATE')
              AND NOT EXISTS (
               SELECT FROM pg_attribute a JOIN pg_class c ON c.oid=a.attrelid
               JOIN pg_namespace n ON n.oid=c.relnamespace
               WHERE n.nspname='hookstride_data' AND c.relkind IN ('r','p')
                 AND a.attnum>0 AND NOT a.attisdropped
                 AND has_column_privilege(%s,c.oid,a.attnum,'SELECT,INSERT,UPDATE,REFERENCES')
              )""",
        (role, role, role),
    )
    if cursor.fetchone() != (True,):
        raise ExpansionRefused("Ops publisher has unexpected existing schema privileges.")


def verify_created_acls(cursor, role):
    cursor.execute(
        """WITH new_functions AS (
               SELECT p.* FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace
               WHERE n.nspname='hookstride_data' AND p.proname IN (
                   'project_ops_hold_publish','project_ops_hold_observe',
                   'guard_ops_hold_delivery_acquisition','destination_ops_hold_change',
                   'destination_ops_pause_publish','destination_ops_resume_publish',
                   'destination_ops_pause_allows_candidate','guard_ops_destination_hold_acquisition',
                   'workspace_ops_hold_publish','guard_ops_workspace_hold',
                   'ops_workspace_hold_catalog_v1','workspace_ops_hold_publish_v1',
                   'check_ops_workspace_hold_request_deadline'
               )
           ), new_tables AS (
               SELECT c.* FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
               WHERE n.nspname='hookstride_data' AND c.relname IN (
                   'ops_delivery_hold_projection','ops_destination_hold_projection',
                   'ops_destination_hold_receipts','ops_workspace_hold_projection',
                   'ops_workspace_hold_receipts','ops_workspace_hold_release'
               )
           )
           SELECT (SELECT count(*) FROM new_functions)=13
              AND (SELECT count(*) FROM new_tables)=6
              AND NOT EXISTS (
                  SELECT FROM new_tables c WHERE c.relowner<>session_user::regrole::oid
                    OR EXISTS (
                       SELECT FROM aclexplode(coalesce(c.relacl,acldefault('r',c.relowner))) a
                       WHERE a.grantee<>c.relowner
                    ) OR EXISTS (
                        SELECT FROM pg_attribute a WHERE a.attrelid=c.oid AND a.attacl IS NOT NULL
                    )
              ) AND NOT EXISTS (
                  SELECT FROM new_functions f WHERE f.proowner<>session_user::regrole::oid
                    OR EXISTS (
                       SELECT FROM aclexplode(coalesce(f.proacl,acldefault('f',f.proowner))) a
                       WHERE a.grantee<>f.proowner AND NOT (
                           a.grantor=f.proowner AND a.privilege_type='EXECUTE'
                           AND NOT a.is_grantable AND (
                               (f.proname='workspace_ops_hold_publish_v1'
                                   AND a.grantee=to_regrole(%s)::oid)
                               OR (f.proname='destination_ops_pause_allows_candidate'
                                   AND a.grantee=to_regrole(%s)::oid)
                           )
                       )
                    )
              )""",
        (role, WORKER),
    )
    if cursor.fetchone() != (True,):
        raise ExpansionRefused("Unexpected owner or direct grant on installed Ops objects.")


def verified(cursor, target, role, source):
    verify_created_acls(cursor, role)
    cursor.execute(
        """SELECT version,target, publisher=to_regrole(%s)::oid,source_sha256,catalog_sha256,
                  catalog_sha256=hookstride_data.ops_workspace_hold_catalog_v1()
            FROM hookstride_data.ops_workspace_hold_release""",
        (role,),
    )
    rows = cursor.fetchall()
    if len(rows) != 1:
        raise ExpansionRefused("Unexpected Ops schema release ledger.")
    version, actual_target, bound, applied, evidence, matches = rows[0]
    if (version, actual_target, bound, applied, matches) != (1, target, True, source, True):
        raise ExpansionRefused("Unexpected installed Ops release or catalog fingerprint.")
    cursor.execute(
        """SELECT has_function_privilege(%s,%s,'EXECUTE')
            AND NOT has_function_privilege(%s,%s,'EXECUTE')
            AND NOT has_function_privilege(%s,%s,'EXECUTE')
            AND NOT has_function_privilege(%s,%s,'EXECUTE')
            AND has_function_privilege(%s,%s,'EXECUTE')""",
        (role, ENTRY, role, INNER, FLEET_PUBLISHER, ENTRY, FLEET_PUBLISHER, INNER,
         WORKER, CANDIDATE),
    )
    if cursor.fetchone() != (True,):
        raise ExpansionRefused("Installed Ops release has unexpected role capabilities.")
    return evidence


def expand(conn, *, database, target, role, endpoint, approved=None):
    if not conn.autocommit or conn.info.transaction_status != TransactionStatus.IDLE:
        raise ExpansionRefused("Go Ops expansion requires its own durable transaction.")
    parts, source = release()
    with conn.transaction(), conn.cursor() as cursor:
        if approved is None:
            cursor.execute("SET TRANSACTION READ ONLY")
        cursor.execute("SET LOCAL search_path=pg_catalog")
        cursor.execute("SET LOCAL lock_timeout='5s'")
        cursor.execute("SET LOCAL statement_timeout='30s'")
        cursor.execute("SET LOCAL synchronous_commit=on")
        endpoint_id = endpoint_fingerprint(cursor, conn, endpoint)
        if approved is not None:
            cursor.execute(
                "SELECT pg_advisory_xact_lock(hashtextextended('ops-go-hold-expansion',0))"
            )
        baseline(cursor, database, target, role)
        fleet_baseline = baseline_fingerprint(cursor, role, endpoint)
        plan = hashlib.sha256(json.dumps([
            1, database, str(target), role, *endpoint_id, fleet_baseline, source,
        ]).encode()).hexdigest()
        if approved is not None and approved != plan:
            raise ExpansionRefused("Exact endpoint and baseline approval hash required.")
        cursor.execute(
            "SELECT to_regclass('hookstride_data.ops_workspace_hold_release') IS NOT NULL"
        )
        exists = cursor.fetchone()[0]
        if exists:
            evidence = verified(cursor, target, role, source)
        else:
            cursor.execute(
                """SELECT EXISTS (
                    SELECT FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
                    WHERE n.nspname='hookstride_data' AND c.relname LIKE 'ops%%hold%%'
                ) OR EXISTS (
                    SELECT FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace
                    WHERE n.nspname='hookstride_data' AND (
                        p.proname LIKE '%%ops%%hold%%' OR p.proname LIKE 'destination_ops_pause%%'
                        OR p.proname LIKE 'destination_ops_resume%%'
                    )
                ) OR EXISTS (
                    SELECT FROM pg_trigger t JOIN pg_class c ON c.oid=t.tgrelid
                    JOIN pg_namespace n ON n.oid=c.relnamespace
                    WHERE n.nspname='hookstride_data' AND t.tgname LIKE 'ops%%hold%%'
                )"""
            )
            if cursor.fetchone() != (False,):
                raise ExpansionRefused("Unversioned Ops hold objects; reconcile without replacing.")
            evidence = None
            if approved is not None:
                for part in parts:
                    cursor.execute(part)
                cursor.execute(sql.SQL("GRANT USAGE ON SCHEMA hookstride_data TO {}").format(
                    sql.Identifier(role)
                ))
                cursor.execute(sql.SQL("GRANT EXECUTE ON FUNCTION {} TO {}").format(
                    sql.SQL(ENTRY), sql.Identifier(role)
                ))
                cursor.execute(sql.SQL("GRANT EXECUTE ON FUNCTION {} TO {}").format(
                    sql.SQL(CANDIDATE), sql.Identifier(WORKER)
                ))
                cursor.execute(
                    """INSERT INTO hookstride_data.ops_workspace_hold_release
                       SELECT 1,%s,to_regrole(%s)::oid,%s,
                              hookstride_data.ops_workspace_hold_catalog_v1()""",
                    (target, role, source),
                )
                evidence = verified(cursor, target, role, source)
    return {"version": 1, "plan_sha256": plan, "source_sha256": source,
            "installed_catalog_sha256": evidence}


def qualify_cli_transport(conn):
    # PQconninfo reports effective values even when they equal this
    # libpq build's compiled defaults; get_parameters() omits those.
    effective = {
        option.keyword: option.val for option in conn.pgconn.info
        if option.keyword in (b"sslmode", b"gssencmode")
    }
    if (
        effective.get(b"sslmode") != b"verify-full"
        or effective.get(b"gssencmode") != b"disable"
        or not conn.pgconn.ssl_in_use
    ):
        raise ExpansionRefused("The owner session must negotiate verify-full TLS without GSS.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", required=True)
    parser.add_argument("--target", required=True, type=UUID)
    parser.add_argument("--ops-publisher-role", required=True)
    parser.add_argument("--expected-system-identifier", required=True, type=int)
    parser.add_argument("--expected-server-address", required=True, type=ip_address)
    parser.add_argument("--expected-server-port", required=True, type=int)
    parser.add_argument("--expected-publisher-oid", required=True, type=int)
    parser.add_argument("--apply-plan")
    args = parser.parse_args()
    try:
        dsn = os.environ["HOOKSTRIDE_OPS_GO_SCHEMA_OWNER_DSN"]
        params = conninfo_to_dict(dsn)
        if (
            params.get("dbname") != args.database or params.get("sslmode") != "verify-full"
            or not params.get("host") or not params.get("port")
            or any(key in params for key in ("service", "hostaddr"))
            or "," in params["host"] or "," in params["port"]
        ):
            raise ExpansionRefused("Owner DSN must pin one TLS host, port, and database.")
        if (
            not args.target.int or args.expected_system_identifier < 1
            or not 1 <= args.expected_server_port <= 65535
            or not 1 <= args.expected_publisher_oid < 2**32
        ):
            raise ExpansionRefused("Expected nonzero endpoint and publisher identity pins.")
        endpoint = ApprovedEndpoint(
            str(args.expected_system_identifier), str(args.expected_server_address),
            args.expected_server_port, args.expected_publisher_oid,
        )
        with psycopg.connect(dsn, autocommit=True, gssencmode="disable") as conn:
            qualify_cli_transport(conn)
            result = expand(
                conn, database=args.database, target=args.target, role=args.ops_publisher_role,
                endpoint=endpoint, approved=args.apply_plan,
            )
        print(json.dumps(result, sort_keys=True))
    except (ExpansionRefused, KeyError, psycopg.Error) as exc:
        message = str(exc) if isinstance(exc, ExpansionRefused) else "Go Ops expansion unverified."
        parser.exit(1, f"{message}\n")


if __name__ == "__main__":
    main()
