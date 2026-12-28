"""Restricted, exact same-database scope refresh after committed fleet preparation.

No legacy grant, purchase, target publication or role is created here.
"""
import hashlib
import os
from contextlib import ExitStack, contextmanager
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

import psycopg
from django.db import connection
from psycopg.conninfo import conninfo_to_dict

from apps.billing.go_escrow import GoEscrowConflict

PAGE_SIZE = 100


def _strict_url(value):
    """Reject implicit libpq routing, fallback and ambient TLS parameters."""
    try:
        url = urlsplit(value)
        params = parse_qs(url.query, keep_blank_values=True, strict_parsing=True)
        if (
            url.scheme not in {"postgresql", "postgres"}
            or not url.hostname or "," in url.hostname or not url.port
            or not url.username or not url.password or url.fragment
            or not url.path.startswith("/") or url.path.count("/") != 1
            or len(params.get("sslmode", [])) != 1
            or params["sslmode"] != ["verify-full"]
            or len(params.get("sslrootcert", [])) != 1
            or not Path(params["sslrootcert"][0]).is_absolute()
            or set(params) - {"sslmode", "sslrootcert", "application_name"}
            or any(len(v) != 1 for v in params.values())
            or any(key in os.environ for key in (
                "PGSERVICE", "PGSERVICEFILE", "PGHOSTADDR", "PGOPTIONS", "PGSSLKEY",
                "PGSSLCERT", "PGSSLROOTCERT", "PGSSLMODE", "PGCHANNELBINDING",
            ))
        ):
            raise ValueError
        parsed = conninfo_to_dict(value)
        if (
            set(parsed) - {"host", "port", "dbname", "user", "password",
                           "sslmode", "sslrootcert", "application_name"}
            or parsed.get("host") != url.hostname or parsed.get("port") != str(url.port)
            or parsed.get("dbname") != unquote(url.path[1:])
            or parsed.get("user") != unquote(url.username)
            or not parsed.get("password") or "," in parsed.get("host", "")
            or parsed.get("sslmode") != "verify-full"
            or parsed.get("sslrootcert") != params["sslrootcert"][0]
        ):
            raise ValueError
        with Path(parsed["sslrootcert"]).open("rb") as stream:
            ca = stream.read(1024 * 1024 + 1)
        if not ca or len(ca) > 1024 * 1024:
            raise ValueError
        return (parsed["host"], url.port, parsed["dbname"], parsed["user"],
                hashlib.sha256(ca).digest())
    except (ValueError, OSError, KeyError, psycopg.Error):
        raise GoEscrowConflict("Versioned scope publisher TLS identity unavailable.") from None


def _owner_pin(target_id):
    if connection.vendor != "postgresql" or connection.in_atomic_block:
        raise GoEscrowConflict("Versioned scope refresh requires committed PostgreSQL source.")
    with connection.cursor() as cursor:
        cursor.execute(
            """SELECT p.runtime_manifest_digest,current_database()::text,d.oid,
                      inet_server_addr()::text,inet_server_port(),
                      encode(sha256(convert_to(c.system_identifier::text,'UTF8')),'hex'),a.id
               FROM hookstride_data.versioned_billing_connection_pin p
               CROSS JOIN hookstride_data.workspace_escrow_authority a
               CROSS JOIN pg_control_system() c JOIN pg_database d ON d.datname=current_database()
               WHERE p.singleton AND a.singleton AND a.id=%s AND p.target_id=a.id
                 AND p.database_oid=d.oid AND p.server_address=inet_server_addr()
                 AND p.server_port=inet_server_port()
                 AND p.system_identifier_sha256=encode(sha256(convert_to(
                      c.system_identifier::text,'UTF8')),'hex')
                 AND p.commissioning_until>clock_timestamp()
                 AND NOT pg_is_in_recovery()
                 AND hookstride_data.versioned_billing_connection_pins_private()""",
            (target_id,),
        )
        row = cursor.fetchone()
    if row is None:
        raise GoEscrowConflict("Versioned scope publisher owner pin unavailable.")
    return row[0], row[1:]


@contextmanager
def scope_publishers(target_id):
    """Only service-role connections, never pass the source owner's credentials."""
    manifest, identity = _owner_pin(target_id)
    dsn_names = {
        "event_scope": "HOOKSTRIDE_EVENT_PLAN_SCOPE_PUBLISHER_DSN",
        "custom_scope": "HOOKSTRIDE_CUSTOM_SCOPE_PUBLISHER_DSN",
        "polling_publisher": "HOOKSTRIDE_VERSIONED_POLLING_PUBLISHER_DSN",
        "replay_publisher": "HOOKSTRIDE_VERSIONED_REPLAY_PUBLISHER_DSN",
        "inbound_scope": "HOOKSTRIDE_VERSIONED_INBOUND_SCOPE_DSN",
    }
    # Distinct service audiences are discovered from installed reviewed SQL,
    # never a per-workspace product flag. Full checkout readiness is separate.
    with connection.cursor() as cursor:
        cursor.execute("""
            SELECT to_regprocedure(
                    'hookstride_data.publish_versioned_mtls_delivery(uuid,text,uuid,bigint)'
                   ) IS NOT NULL,
                   to_regprocedure(
                    'hookstride_data.publish_versioned_mtls_inbound(uuid,text,uuid,bigint)'
                   ) IS NOT NULL
        """)
        outbound_mtls,inbound_mtls=cursor.fetchone()
    if outbound_mtls:
        dsn_names["mtls_publisher"]="HOOKSTRIDE_VERSIONED_MTLS_PUBLISHER_DSN"
    if inbound_mtls:
        dsn_names["mtls_inbound_publisher"]="HOOKSTRIDE_VERSIONED_INBOUND_MTLS_PUBLISHER_DSN"
    dsns = {kind: os.environ.get(name, "") for kind, name in dsn_names.items()}
    parsed = {kind: _strict_url(dsn) for kind, dsn in dsns.items()}
    values = list(parsed.values())
    first = values[0]
    if (
        len({value[3] for value in values}) != len(values)
        or any(value[:3] != first[:3] or value[4] != first[4] for value in values)
        or first[2] != identity[0]
    ):
        raise GoEscrowConflict("Versioned scope publisher roles or TLS trust differ.")
    with ExitStack() as stack:
        publishers = {}
        for kind, dsn in dsns.items():
            conn = stack.enter_context(psycopg.connect(
                dsn, autocommit=True, connect_timeout=5, gssencmode="disable",
            ))
            if conn.info.user != parsed[kind][3]:
                raise GoEscrowConflict("Versioned scope publisher role differs.")
            _assert_connection(conn, identity)
            publishers[kind] = conn
        # Actual scoped publishers must heartbeat even before the first
        # versioned workspace exists. Never infer either role from the
        # other or from a configured DSN.
        for kind in ("event_scope", "custom_scope"):
            _heartbeat(publishers[kind], identity, target_id, manifest, kind)
        yield manifest, identity, publishers


def _assert_connection(conn, identity):
    row = conn.execute(
        """SELECT database_name,database_oid,server_address,server_port,
                  system_identifier_sha256,target_id
           FROM hookstride_data.versioned_billing_connection_identity()""",
    ).fetchone()
    if row != identity:
        raise GoEscrowConflict("Versioned scope publisher physical database differs.")


def _heartbeat(conn, identity, target_id, manifest, kind):
    _assert_connection(conn, identity)
    valid = conn.execute(
        """SELECT expires>clock_timestamp() AND expires<=clock_timestamp()+interval '120 seconds'
           FROM (SELECT hookstride_data.versioned_billing_role_heartbeat(%s,%s,%s) expires) s""",
        (kind, target_id, manifest),
    ).fetchone()
    if valid != (True,):
        raise GoEscrowConflict("Versioned scope publisher heartbeat unavailable.")


def refresh_workspace_scope(workspace_id, target_id, scope):
    """Refresh every current paid/free lot in bounded pages, no workspace flag."""
    manifest, identity, publishers = scope
    if _owner_pin(target_id) != (manifest, identity):
        raise GoEscrowConflict("Versioned scope publisher owner pin changed.")
    for kind in ('event_scope', 'custom_scope'):
        if kind in publishers:
            _heartbeat(publishers[kind], identity, target_id, manifest, kind)
    with connection.cursor() as cursor:
        cursor.execute(
            """SELECT EXISTS(SELECT FROM hookstride_data.event_plan_meter_lots
                   WHERE workspace_id=%s AND target_id=%s AND sealed_at IS NULL),
               to_regclass('hookstride_data.custom_period_grants') IS NOT NULL""",
            (workspace_id, target_id),
        )
        event_plan, custom_schema = cursor.fetchone()
        if custom_schema:
            cursor.execute(
                """SELECT EXISTS(SELECT FROM hookstride_data.custom_period_grants
                   WHERE workspace_id=%s AND target_id=%s AND sealed_at IS NULL)""",
                (workspace_id, target_id),
            )
            custom = cursor.fetchone()[0]
        else:
            cursor.execute(
                """SELECT EXISTS(SELECT FROM public.billing_customworkspaceperiod
                   WHERE workspace_id=%s AND starts_at IS NOT NULL)""",
                (workspace_id,),
            )
            if cursor.fetchone()[0]:
                raise GoEscrowConflict("Versioned Custom authority unavailable.")
            custom = False
    if event_plan == custom:
        if event_plan:
            raise GoEscrowConflict("Conflicting versioned scope authority.")
        return False
    kind = "event_scope" if event_plan else "custom_scope"
    conn = publishers.get(kind)
    if conn is None:
        raise GoEscrowConflict("Versioned scope publisher role unavailable.")
    # Fixed trusted statements, no external identifier interpolation.
    if event_plan:
        select = """SELECT lot_id FROM hookstride_data.event_plan_meter_lots
                    WHERE workspace_id=%s AND target_id=%s AND sealed_at IS NULL
                      AND (period_ends_at IS NULL OR period_ends_at>clock_timestamp())
                      AND (%s::uuid IS NULL OR lot_id>%s::uuid)
                    ORDER BY lot_id LIMIT %s"""
        refresh = "SELECT hookstride_data.refresh_event_plan_lot_scope(%s,%s,%s)"
    else:
        select = """SELECT period_id FROM hookstride_data.custom_period_grants
                    WHERE workspace_id=%s AND target_id=%s AND sealed_at IS NULL
                      AND ends_at>clock_timestamp()
                      AND (%s::uuid IS NULL OR period_id>%s::uuid)
                    ORDER BY period_id LIMIT %s"""
        refresh = "SELECT hookstride_data.refresh_custom_period_scope(%s,%s,%s)"
    after = None
    count = 0
    while True:
        with connection.cursor() as cursor:
            cursor.execute(select, (workspace_id, target_id, after, after, PAGE_SIZE))
            page = cursor.fetchall()
        if not page:
            break
        for (row_id,) in page:
            _heartbeat(conn, identity, target_id, manifest, kind)
            # Never hold source/account project locks across private I/O.
            with conn.transaction():
                conn.execute("SET LOCAL statement_timeout='5s'")
                row = conn.execute(refresh, (workspace_id, target_id, row_id)).fetchone()
                if row is None or row[0] is None:
                    raise GoEscrowConflict("Versioned scope publisher receipt unavailable.")
            count += 1
        after = page[-1][0]
    if not count:
        return False
    # Verify the actual current source roster and lease after all refreshes.
    # Do not report a workspace ready based on an earlier partial page.
    with connection.cursor() as cursor:
        if event_plan:
            cursor.execute(
                """SELECT EXISTS(SELECT FROM hookstride_data.event_plan_meter_lots l
                     WHERE l.workspace_id=%s AND l.target_id=%s AND l.sealed_at IS NULL
                       AND (l.period_ends_at IS NULL OR l.period_ends_at>clock_timestamp()))
                   AND NOT EXISTS(
                     SELECT FROM hookstride_data.event_plan_meter_lots l
                     WHERE l.workspace_id=%s AND l.target_id=%s AND l.sealed_at IS NULL
                       AND (l.period_ends_at IS NULL OR l.period_ends_at>clock_timestamp())
                       AND ((l.authority_until IS NULL OR l.authority_until<=clock_timestamp())
                            OR NOT hookstride_data.event_plan_meter_source_matches(l)
                            OR ARRAY(SELECT p.project_id FROM hookstride_data.
                                     event_plan_meter_current_projects p
                                     WHERE p.lot_id=l.lot_id ORDER BY p.project_id)
                              IS DISTINCT FROM hookstride_data.event_plan_exact_active_roster(
                                  l.workspace_id,l.target_id)))""",
                (workspace_id, target_id, workspace_id, target_id),
            )
        else:
            cursor.execute(
                """SELECT g.authority_until>clock_timestamp() AND g.published_at=g.starts_at
                      AND hookstride_data.custom_scope_paid_source(
                          g.period_id,g.workspace_id,g.target_id,g.runtime_manifest_digest)
                      AND ARRAY(SELECT p.project_id FROM hookstride_data.
                                     custom_period_current_projects p
                                     WHERE p.period_id=g.period_id ORDER BY p.project_id)
                          IS NOT DISTINCT FROM hookstride_data.custom_exact_active_roster(
                              g.workspace_id,g.period_id)
                   FROM hookstride_data.custom_period_grants g
                   WHERE g.workspace_id=%s AND g.target_id=%s AND g.sealed_at IS NULL
                     AND g.ends_at>clock_timestamp()""",
                (workspace_id, target_id),
            )
        return cursor.fetchone() == (True,)


def refresh_versioned_workspace(target, workspace_id, target_id, delivery_key, scope):
    """After actual config commit, refresh financial scope then optional transports."""
    from apps.controlplane.go_versioned_inbound_refresh import publish_versioned_workspace_inbound
    from apps.controlplane.go_versioned_mtls_refresh import (
        publish_versioned_workspace_inbound_mtls,
        publish_versioned_workspace_mtls,
    )
    from apps.controlplane.go_versioned_polling_refresh import publish_versioned_workspace_polling
    from apps.controlplane.go_versioned_replay_refresh import publish_versioned_workspace_replay

    manifest, identity, publishers = scope
    ready = refresh_workspace_scope(workspace_id, target_id, scope)
    # Historical funded polling and recovery must remain separately
    # maintainable after commercial expiry. They never mint new credits.
    for kind in ("polling_publisher", "replay_publisher", "inbound_scope"):
        _assert_connection(publishers[kind], identity)
    publish_versioned_workspace_polling(
        target, publishers["polling_publisher"], workspace_id, expected_target_id=target_id,
    )
    publish_versioned_workspace_replay(
        target, publishers["replay_publisher"], workspace_id, delivery_key,
        expected_target_id=target_id,
    )
    inbound_ready = publish_versioned_workspace_inbound(
        publishers["inbound_scope"],workspace_id,target_id,manifest,
    )
    for kind,operation in (
        ("mtls_publisher",publish_versioned_workspace_mtls),
        ("mtls_inbound_publisher",publish_versioned_workspace_inbound_mtls),
    ):
        if kind in publishers:
            _assert_connection(publishers[kind],identity)
            operation(target,publishers[kind],workspace_id,expected_target_id=target_id)
    if not ready or not inbound_ready:
        return False
    # Exact current committed source generation and all currently active
    # polling routes must be usable before claiming a completed scope cycle.
    with connection.cursor() as cursor:
        cursor.execute(
            """SELECT NOT EXISTS(
                 SELECT FROM public.webhooks_project s
                 LEFT JOIN hookstride_data.projects p ON p.id=s.id
                 WHERE s.account_id=%s AND s.is_active AND s.environment='production'
                   AND (p.id IS NULL OR NOT p.active
                        OR p.versioned_billing_target_id IS DISTINCT FROM %s
                        OR p.versioned_delivery_target_id IS DISTINCT FROM %s
                        OR NOT hookstride_data.versioned_delivery_configuration_fresh(s.id,false)))
               """,(workspace_id,target_id,target_id),
        )
        if cursor.fetchone() != (True,):
            return False
        cursor.execute(
            """SELECT NOT EXISTS(
                 SELECT FROM public.ingress_incomingsource r
                 JOIN public.webhooks_project p ON p.id=r.project_id
                 LEFT JOIN hookstride_data.event_plan_inbound_source_projection x
                   ON x.source_id=r.id AND x.project_id=p.id AND x.workspace_id=p.account_id
                 LEFT JOIN hookstride_data.inbound_source_configs c
                   ON c.id=r.id AND c.project_id=p.id
                 WHERE p.account_id=%s AND p.is_active AND p.environment='production'
                   AND r.is_active AND (x.source_id IS NULL OR x.target_id IS DISTINCT FROM %s
                     OR x.expires_at<=clock_timestamp()
                     OR x.source_revision IS DISTINCT FROM r.updated_at
                     OR x.snapshot_sha256 IS DISTINCT FROM sha256(c.config)))""",
            (workspace_id,target_id),
        )
        if cursor.fetchone() != (True,):
            return False
        after = (None, None)
        while True:
            cursor.execute(
                """SELECT e.project_id,e.id FROM public.webhooks_endpoint e
                   JOIN public.webhooks_project s ON s.id=e.project_id
                   WHERE s.account_id=%s AND s.is_active AND s.environment='production'
                     AND e.is_active AND e.transport='polling'
                     AND (%s::uuid IS NULL OR (e.project_id,e.id)>(%s::uuid,%s::uuid))
                   ORDER BY e.project_id,e.id LIMIT %s""",
                (workspace_id, after[0], *after, PAGE_SIZE),
            )
            endpoints = cursor.fetchall()
            if not endpoints:
                break
            for project, destination in endpoints:
                cursor.execute(
                    "SELECT hookstride_data.assert_event_plan_polling"
                    "(%s,%s,%s,%s,true)",
                    (project,destination,target_id,manifest),
                )
            after = endpoints[-1]
    return _mtls_scope_current(workspace_id,target_id,manifest,publishers)


def _mtls_scope_current(workspace_id,target_id,manifest,publishers):
    """Exact owner readback after current committed publisher calls."""
    with connection.cursor() as cursor:
        cursor.execute("""
            SELECT to_regprocedure(
                 'hookstride_data.versioned_mtls_delivery_current(uuid,uuid)') IS NOT NULL,
                   to_regprocedure(
                 'hookstride_data.versioned_mtls_current_binding(bytea,bytea,uuid,text)'
                   ) IS NOT NULL
        """)
        outbound_mtls,inbound_mtls=cursor.fetchone()
        if outbound_mtls:
            if "mtls_publisher" not in publishers:
                return False
            cursor.execute("""
                SELECT NOT EXISTS(
                    SELECT FROM public.destinations_endpointmtlscredential c
                    JOIN public.webhooks_endpoint e ON e.id=c.endpoint_id
                    JOIN public.webhooks_project p ON p.id=e.project_id
                    WHERE p.account_id=%s AND p.is_active AND p.environment='production'
                      AND e.is_active AND c.required_at IS NOT NULL
                      AND NOT hookstride_data.versioned_mtls_delivery_current(p.id,e.id)
                )
            """,(workspace_id,))
            if cursor.fetchone()!=(True,):
                return False
        if inbound_mtls:
            if "mtls_inbound_publisher" not in publishers:
                return False
            cursor.execute("""
                SELECT hookstride_data.versioned_mtls_workspace_until(%s,%s,%s)
            """,(workspace_id,target_id,manifest))
            paid_mtls=cursor.fetchone()[0]
            from apps.billing.workspace_entitlements import verified_versioned_resource_plan

            plan=verified_versioned_resource_plan(workspace_id)
            if plan is None or plan[0]=="unavailable":
                return False
            if (plan[0] in {"flex","team","custom"}) != (paid_mtls is not None):
                return False
            if paid_mtls is not None:
                cursor.execute("""
                    SELECT NOT EXISTS(
                      SELECT FROM public.destinations_inboundmtlscredential c
                      JOIN public.webhooks_project p ON p.id=c.project_id
                        AND p.account_id=c.account_id
                      WHERE p.account_id=%s AND p.is_active AND p.environment='production'
                        AND c.environment='production' AND c.revoked_at IS NULL
                        AND c.expires_at>clock_timestamp()
                        AND c.certificate_expires_at>clock_timestamp()
                        AND NOT EXISTS(SELECT FROM hookstride_data.versioned_mtls_current_binding(
                           decode(c.external_digest,'hex'),decode(c.certificate_fingerprint,'hex'),
                           %s,%s))
                    )
                """,(workspace_id,target_id,manifest))
                if cursor.fetchone()!=(True,):
                    return False
    return True
