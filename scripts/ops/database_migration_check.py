"""Read-only PostgreSQL migration checks. Connection strings come only from env.

No dump, restore, service restart, HTTP delivery or connection-string change is
performed here. Public output contains only counts and boolean checks. Use an
operator-controlled environment with the separately recovered signing keyring.
"""

import argparse
import hashlib
import hmac
import json
import os
import sys
from contextlib import contextmanager
from pathlib import Path

import psycopg
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

REQUIRED_TABLES = {"django_migrations", "webhooks_project", "webhooks_endpoint", "webhooks_event"}


class CheckFailed(Exception):
    """Only static, non-secret operator-facing reasons belong in this exception."""


def connection_parameters(name):
    try:
        value = os.environ[name]
        parameters = conninfo_to_dict(value)
        if not all(parameters.get(key) for key in ("host", "dbname", "user", "password")):
            raise ValueError
        if parameters.get("sslmode", "require") not in {"require", "verify-ca", "verify-full"}:
            raise ValueError
        if (
            "-pooler." in parameters["host"]
            or parameters.get("port") == "6543"
            or "," in parameters["host"]
            or parameters.get("hostaddr")
        ):
            raise ValueError
        parameters.setdefault("sslmode", "require")
        parameters["connect_timeout"] = "10"
        # Caller-supplied session options cannot disable the read-only guard.
        parameters["options"] = "-c default_transaction_read_only=on -c statement_timeout=60000"
        return parameters
    except KeyError, ValueError, psycopg.Error:
        raise CheckFailed(
            "Supply private TLS direct/session connections in the named environment variables."
        ) from None


@contextmanager
def database(name):
    with psycopg.connect(**connection_parameters(name)) as connection:
        connection.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        connection.execute("SET LOCAL TIME ZONE 'UTC'")
        if not connection.pgconn.ssl_in_use:
            raise CheckFailed("TLS transport is required.")
        yield connection


def public_objects(connection):
    return connection.execute(
        "SELECT c.relname,c.relkind FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace "
        "WHERE n.nspname='public' AND c.relkind IN ('r','p','S','v','m','f') ORDER BY 1"
    ).fetchall()


def ensure_empty_target(connection):
    occupied = (
        bool(public_objects(connection))
        or connection.execute(
            "SELECT EXISTS(SELECT 1 FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace "
            "WHERE n.nspname='public') OR EXISTS(SELECT 1 FROM pg_type t "
            "JOIN pg_namespace n ON n.oid=t.typnamespace WHERE n.nspname='public')"
        ).fetchone()[0]
    )
    if occupied:
        raise CheckFailed("Target public schema is occupied; no overwrite is authorized.")


def ensure_source(connection):
    objects = public_objects(connection)
    if not {name for name, kind in objects if kind in {"r", "p"}} >= REQUIRED_TABLES:
        raise CheckFailed("Source is missing required Hookstride tables.")
    # Managed provider schemas cannot be silently omitted from an application copy.
    dependencies = connection.execute(
        "SELECT EXISTS(SELECT 1 FROM pg_constraint c "
        "JOIN pg_class a ON a.oid=c.conrelid JOIN pg_namespace an ON an.oid=a.relnamespace "
        "JOIN pg_class b ON b.oid=c.confrelid JOIN pg_namespace bn ON bn.oid=b.relnamespace "
        "WHERE c.contype='f' AND an.nspname='public' AND bn.nspname<>'public')"
    ).fetchone()[0]
    if dependencies or any(kind in {"p", "f"} for _, kind in objects):
        raise CheckFailed("Source needs an explicit dependency/partition migration plan.")
    return objects


def ensure_quiescent(connection):
    active = connection.execute(
        "SELECT count(*) FROM public.webhooks_event WHERE status='delivering'"
    ).fetchone()[0]
    if active:
        raise CheckFailed("Delivery claims remain; drain/reconcile workers before the final copy.")


def table_fingerprint(connection, name):
    # Sort complete serialized rows, so tables without an ordinary primary key
    # are checked too. Only a bounded cursor batch is retained in Python memory.
    digest, count = hashlib.sha256(), 0
    with connection.cursor(name="migration_rows") as cursor:
        cursor.execute(
            sql.SQL(
                "SELECT row_to_json(t)::text FROM public.{} t "
                'ORDER BY row_to_json(t)::text COLLATE "C"'
            ).format(sql.Identifier(name))
        )
        for (row,) in cursor:
            encoded = row.encode("utf-8")
            digest.update(len(encoded).to_bytes(8, "big"))
            digest.update(encoded)
            count += 1
    return count, digest.digest()


def columns(connection):
    return connection.execute(
        # pg_dump preserves live column order but compacts physical attnum gaps
        # left by dropped fields. Compare logical order, not physical positions.
        "SELECT table_name,column_name,data_type,udt_schema,udt_name,"
        "is_nullable,column_default,identity_generation FROM information_schema.columns "
        "WHERE table_schema='public' ORDER BY table_name,ordinal_position"
    ).fetchall()


# pg_dump can expand a varchar-array-to-text-array cast into per-element casts.
# Recognize only the observed built-in enum checks and their exact members.
# Do not normalize arbitrary expressions, identifiers, types, operators or flags.
_BUILTIN_ENUM_CHECKS = {
    ("alerts_projectalertchannel", "alert_channel_kind_valid"): (
        "kind", ("email", "webhook", "slack", "discord", "teams", "pagerduty"),
    ),
    ("alerts_recoveryalertoutbox", "alert_recovery_kind_valid"): (
        "kind", ("circuit_opened", "delivery_recovered"),
    ),
    ("ingress_testingworkspacedestination", "testing_destination_signing_protocol"): (
        "signing_protocol", ("legacy", "standard"),
    ),
    ("ingress_testingworkspaceroute", "testing_route_payload_format"): (
        "payload_format", ("envelope", "raw", "mapped"),
    ),
    ("ingress_testingworkspacesimulationattempt", "testing_attempt_kind_valid"): (
        "kind", ("retry", "manual", "auto_recovery", "auto_sweep"),
    ),
    ("webhooks_endpoint", "wh_endpoint_auto_replay_trigger_valid"): (
        "auto_replay_trigger", ("successful_delivery", "scheduled_sweeps"),
    ),
    ("webhooks_endpoint", "wh_endpoint_signing_protocol_valid"): (
        "signing_protocol", ("hookstride_hmac", "standard_webhooks"),
    ),
    ("destinations_destinationsecretchallenge", "dest_stepup_operation"): (
        "operation", ("reveal", "rotate"),
    ),
}


# Exact restored rendering observed for the combined auth foundation's
# enterprise contract guard. Preserve the non-empty reference AND the full
# ordered status predicate; no generic expression/cast rewriting.
_ENTERPRISE_REFERENCE_STATUS = (
    "CHECK (((NOT ((reference)::text = ''::text)) AND ((status)::text = ANY "
    "((ARRAY['approved'::character varying, 'revoked'::character varying, "
    "'superseded'::character varying])::text[]))))",
    "CHECK (((NOT ((reference)::text = ''::text)) AND ((status)::text = ANY "
    "(ARRAY[('approved'::character varying)::text, ('revoked'::character varying)::text, "
    "('superseded'::character varying)::text]))))",
)


# Exact restored rendering for the destination secret challenge guard.
# The attempts bound is integral to the check, not a separate relaxed enum.
_STEPUP_METHOD_ATTEMPTS = (
    "CHECK (((attempts <= 5) AND ((method)::text = ANY "
    "((ARRAY['totp'::character varying, 'email'::character varying])::text[]))))",
    "CHECK (((attempts <= 5) AND ((method)::text = ANY "
    "(ARRAY[('totp'::character varying)::text, ('email'::character varying)::text]))))",
)


def canonical_constraint(table, name, definition):
    if ((table, name) == (
            "billing_workspaceenterprisecontract", "enterprise_contract_reference_status",
        )
            and definition == _ENTERPRISE_REFERENCE_STATUS[1]):
        definition = _ENTERPRISE_REFERENCE_STATUS[0]
    if ((table, name) == (
            "destinations_destinationsecretchallenge", "dest_stepup_method_attempts",
        )
            and definition == _STEPUP_METHOD_ATTEMPTS[1]):
        definition = _STEPUP_METHOD_ATTEMPTS[0]
    rule = _BUILTIN_ENUM_CHECKS.get((table, name))
    if rule is not None:
        column, values = rule
        literals = ", ".join(f"'{value}'::character varying" for value in values)
        expanded = ", ".join(f"('{value}'::character varying)::text" for value in values)
        array_cast = f"CHECK ((({column})::text = ANY ((ARRAY[{literals}])::text[])))"
        element_cast = f"CHECK ((({column})::text = ANY (ARRAY[{expanded}])))"
        if definition == element_cast:
            definition = array_cast
    return table, name, definition


def integrity_definitions(connection):
    # PostgreSQL 18 represents NOT NULL as catalog constraints, unlike 17.
    # Column nullability is already compared in columns(). Reject unvalidated
    # or unenforced NOT NULL on 18 instead of treating it as an equivalent.
    if connection.info.server_version >= 180000:
        invalid = connection.execute(
            "SELECT EXISTS(SELECT 1 FROM pg_constraint c "
            "JOIN pg_class a ON a.oid=c.conrelid "
            "JOIN pg_namespace n ON n.oid=a.relnamespace "
            "WHERE n.nspname='public' AND c.contype='n' "
            "AND (NOT c.convalidated OR NOT c.conenforced OR c.connoinherit))"
        ).fetchone()[0]
        if invalid:
            raise CheckFailed("Unsupported NOT NULL constraint state.")
    constraints = connection.execute(
        "SELECT a.relname,c.conname,pg_get_constraintdef(c.oid) FROM pg_constraint c "
        "JOIN pg_class a ON a.oid=c.conrelid JOIN pg_namespace n ON n.oid=a.relnamespace "
        "WHERE n.nspname='public' AND c.contype<>'n' ORDER BY 1,2"
    ).fetchall()
    indexes = connection.execute(
        "SELECT tablename,indexname,indexdef FROM pg_indexes WHERE schemaname='public' "
        "ORDER BY tablename,indexname"
    ).fetchall()
    views = connection.execute(
        "SELECT c.relname,pg_get_viewdef(c.oid) FROM pg_class c "
        "JOIN pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname='public' "
        "AND c.relkind IN ('v','m') ORDER BY 1"
    ).fetchall()
    return [canonical_constraint(*row) for row in constraints], indexes, views


def signing_keys(connection):
    from django.conf import settings

    if not settings.configured:
        settings.configure(
            WEBHOOK_SIGNING_KEYS=os.environ.get("WEBHOOK_SIGNING_KEYS", ""),
            WEBHOOK_SIGNING_ACTIVE_KEY_ID=os.environ.get("WEBHOOK_SIGNING_ACTIVE_KEY_ID", "k1"),
        )
    from apps.webhooks.signing_secrets import decrypt_signing_secret, keyring

    keyring()
    results = {}
    rows = connection.execute(
        "SELECT id,project_id,signing_secret,signing_secret_ciphertext "
        "FROM public.webhooks_endpoint ORDER BY id"
    )
    for identity, project, legacy, ciphertext in rows:
        if legacy or not ciphertext:
            raise CheckFailed("Signing rows must be encrypted with no legacy plaintext.")
        secret = decrypt_signing_secret(ciphertext, identity, project)
        results[(str(identity), str(project))] = hmac.digest(
            secret.encode(), b"hookstride:private-migration-key-check:v1", "sha256"
        )
    return results


def compare(source, target):
    objects = ensure_source(source)
    if (
        objects != ensure_source(target)
        or columns(source) != columns(target)
        or integrity_definitions(source) != integrity_definitions(target)
    ):
        raise CheckFailed("Source and target application schemas differ.")
    ensure_quiescent(source)
    ensure_quiescent(target)
    tables = [name for name, kind in objects if kind == "r"]
    total = 0
    for name in tables:
        before, after = table_fingerprint(source, name), table_fingerprint(target, name)
        if before[0] != after[0] or not hmac.compare_digest(before[1], after[1]):
            raise CheckFailed("Application table contents differ.")
        total += before[0]
    for name, kind in objects:
        if kind == "S":
            query = sql.SQL("SELECT last_value,is_called FROM public.{}").format(
                sql.Identifier(name)
            )
            if source.execute(query).fetchone() != target.execute(query).fetchone():
                raise CheckFailed("Sequence state differs.")
    original, recovered = signing_keys(source), signing_keys(target)
    if original.keys() != recovered.keys() or any(
        not hmac.compare_digest(value, recovered[key]) for key, value in original.items()
    ):
        raise CheckFailed("Receiver signing-key verification failed.")
    return {
        "tables": len(tables),
        "rows": total,
        "table_contents_match": True,
        "sequence_state_matches": True,
        "encrypted_destinations": len(original),
        "receiver_hmac_keys_match": True,
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=["preflight", "compare"])
    args = parser.parse_args(argv)
    try:
        with (
            database("HOOKSTRIDE_SOURCE_DATABASE_URL") as source,
            database("HOOKSTRIDE_TARGET_DATABASE_URL") as target,
        ):
            if (
                source.info.host == target.info.host
                and source.info.port == target.info.port
                and source.info.dbname == target.info.dbname
            ):
                raise CheckFailed("Source and target must be different databases.")
            if args.mode == "preflight":
                objects = ensure_source(source)
                ensure_empty_target(target)
                report = {
                    "source_tables": sum(kind == "r" for _, kind in objects),
                    "source_postgres_major": source.info.server_version // 10000,
                    "target_postgres_major": target.info.server_version // 10000,
                    "target_public_schema_empty": True,
                    "encrypted_destinations": len(signing_keys(source)),
                    "read_only": True,
                }
                if target.info.server_version // 10000 < source.info.server_version // 10000:
                    raise CheckFailed("Target PostgreSQL must not be older than the source.")
            else:
                report = compare(source, target)
            print(json.dumps(report, sort_keys=True))
        return 0
    except CheckFailed as exc:
        print(json.dumps({"passed": False, "reason": str(exc)}), file=sys.stderr)
        return 1
    except Exception as exc:
        # Driver errors/tracebacks can contain credentials, hosts or row values.
        # No raw exception or connection information may reach operator output.
        print(json.dumps({"passed": False, "error_type": type(exc).__name__}), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
