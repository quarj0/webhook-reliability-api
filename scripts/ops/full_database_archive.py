"""Explicit encrypted public + Go rehearsal archive; never the existing backup default.

Restores only to an isolated, empty, exclusive recovery DB. No source grants,
role creation, deployment, runtime activation or status heartbeat here.
"""

import argparse
import hashlib
import hmac
import json
import os
import re
import resource
import shutil
import stat
import subprocess
import sys
import tempfile
import uuid
from datetime import UTC, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from scripts.ops import database_archive as archive  # noqa: E402
from scripts.ops import database_migration_check as checks  # noqa: E402

SCHEMAS = ("public", "hookstride_data")
GO_REQUIRED = {
    "projects", "destinations", "api_keys", "events", "acceptance_receipts",
    "inbound_receipts", "delivery_outbox", "monthly_usage", "workspace_escrow_authority",
    "workspace_intake_grants", "workspace_intake_projects",
}
SHA256 = re.compile(r"[0-9a-f]{64}")
SYSTEM_ID = re.compile(r"[1-9][0-9]{0,19}")


def refuse(reason):
    raise checks.CheckFailed(reason)


def exists(connection, statement, params=()):
    return connection.execute(statement, params).fetchone()[0] is True


def require_tls_parameters(variable):
    parameters = checks.connection_parameters(variable)
    if parameters.get("sslmode") != "verify-full" or not parameters.get("sslrootcert"):
        refuse("Full archive requires hostname-verified TLS and an explicit trusted CA.")
    return parameters


def source_identity(connection):
    expected_db = os.environ.get("HOOKSTRIDE_FULL_SOURCE_DATABASE", "")
    expected_id = os.environ.get("HOOKSTRIDE_FULL_SOURCE_SYSTEM_IDENTIFIER", "")
    if (not re.fullmatch(r"[A-Za-z0-9_-]{1,63}", expected_db)
            or not SYSTEM_ID.fullmatch(expected_id)):
        refuse("Supply the independently verified source database/system identifier pin.")
    db, system_id = connection.execute(
        "SELECT current_database(),system_identifier::text FROM pg_control_system()",
    ).fetchone()
    if db != expected_db or system_id != expected_id:
        refuse("The exact source database/system identifier differs.")
    return expected_id


def user_schemas(connection):
    return {name for (name,) in connection.execute(
        "SELECT nspname FROM pg_namespace WHERE left(nspname,3)<>'pg_' "
        "AND nspname<>'information_schema'",
    )}


def table_inventory(connection):
    rows = connection.execute(
        "SELECT n.nspname,c.relname,c.relkind FROM pg_class c JOIN pg_namespace n "
        "ON n.oid=c.relnamespace WHERE n.nspname=ANY(%s) AND c.relkind IN ('r','p','f')",
        (list(SCHEMAS),),
    )
    inventory = {name: set() for name in SCHEMAS}
    for schema, name, kind in rows:
        if kind != "r":
            refuse("Full archive requires an explicit partition or foreign table plan.")
        inventory[schema].add(name)
    if not inventory["public"] >= checks.REQUIRED_TABLES or not inventory[
        "hookstride_data"
    ] >= GO_REQUIRED:
        refuse("Required Django or Go archive tables are missing.")
    return inventory


def require_complete_scope(connection):
    if user_schemas(connection) != set(SCHEMAS):
        refuse("Full archive requires exactly the public and hookstride_data user schemas.")
    if exists(connection, "SELECT EXISTS(SELECT FROM pg_extension WHERE extname<>'plpgsql')"):
        refuse("Extension-specific recovery requires a separate reviewed plan.")
    if exists(connection, "SELECT EXISTS(SELECT FROM pg_largeobject_metadata)") or exists(
        connection, "SELECT EXISTS(SELECT FROM pg_event_trigger)",
    ):
        refuse("Global large objects or event triggers require a separate recovery plan.")
    if exists(connection, "SELECT EXISTS(SELECT FROM pg_publication)"):
        refuse("Publication-specific recovery requires a separate reviewed plan.")
    return table_inventory(connection)


def ensure_backup_reader(connection):
    # Do not mistake transaction_read_only for a durable least-privilege role.
    # Inspect actual effective grants (including implicit/default permissions).
    if not exists(connection, """SELECT EXISTS(SELECT FROM pg_roles r
        WHERE r.rolname=current_user AND r.rolname='hookstride_backup'
        AND current_user=session_user AND r.rolcanlogin AND NOT r.rolsuper
        AND NOT r.rolcreatedb AND NOT r.rolcreaterole AND NOT r.rolreplication
        )"""):
        refuse("Use the exact restricted Hookstride backup login.")
    if exists(connection, """SELECT EXISTS(SELECT FROM pg_roles r
        WHERE r.rolname<>current_user AND
          (pg_has_role(current_user::regrole::oid,r.oid,'MEMBER') OR
           (NOT r.rolsuper AND pg_has_role(r.oid,current_user::regrole::oid,'MEMBER'))))"""):
        refuse("The backup login can assume another role or be assumed by another role.")
    bypass = exists(connection, "SELECT rolbypassrls FROM pg_roles WHERE rolname=current_user")
    if exists(connection, """SELECT has_database_privilege(current_database(),'CREATE')
        OR has_database_privilege(current_database(),
           'CONNECT WITH GRANT OPTION, TEMP WITH GRANT OPTION')
        OR EXISTS(SELECT FROM pg_namespace n WHERE n.nspname=ANY(%s)
           AND (has_schema_privilege(n.oid,'CREATE') OR NOT has_schema_privilege(n.oid,'USAGE')
                OR has_schema_privilege(n.oid,'USAGE WITH GRANT OPTION')
                OR n.nspowner=(SELECT oid FROM pg_roles WHERE rolname=current_user)))""",
        (list(SCHEMAS),),
    ):
        refuse("The backup login has schema ownership/write or lacks schema read access.")
    if exists(connection, """SELECT EXISTS(SELECT FROM pg_class c JOIN pg_namespace n
        ON n.oid=c.relnamespace WHERE CASE WHEN n.nspname=ANY(%s)
          AND c.relkind IN ('r','m','v','p','f') THEN
          (c.relowner=(SELECT oid FROM pg_roles WHERE rolname=current_user)
             OR (c.relkind IN ('r','m') AND NOT has_table_privilege(c.oid,'SELECT'))
             OR has_table_privilege(c.oid,'INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER')
             OR has_any_column_privilege(c.oid,'INSERT,UPDATE,REFERENCES')
             OR has_table_privilege(c.oid,'SELECT WITH GRANT OPTION')
             OR has_any_column_privilege(c.oid,'SELECT WITH GRANT OPTION')
             OR ((c.relrowsecurity OR c.relforcerowsecurity) AND NOT %s))
          ELSE false END)""", (list(SCHEMAS), bypass)):
        refuse("Backup table access is incomplete, mutable, delegable, owned, or filters RLS.")
    if exists(connection, """SELECT EXISTS(SELECT FROM pg_class c JOIN pg_namespace n
        ON n.oid=c.relnamespace WHERE CASE WHEN n.nspname=ANY(%s) AND c.relkind='S' THEN
          (NOT has_sequence_privilege(c.oid,'SELECT')
             OR has_sequence_privilege(c.oid,'USAGE,UPDATE,SELECT WITH GRANT OPTION')
             OR c.relowner=(SELECT oid FROM pg_roles WHERE rolname=current_user))
          ELSE false END)""", (list(SCHEMAS),)):
        refuse("Backup sequence access is incomplete or can advance sequence state.")
    if exists(connection, """SELECT EXISTS(SELECT FROM pg_proc p JOIN pg_namespace n
        ON n.oid=p.pronamespace WHERE n.nspname=ANY(%s)
        AND (p.proowner=(SELECT oid FROM pg_roles WHERE rolname=current_user)
             OR has_function_privilege(p.oid,'EXECUTE WITH GRANT OPTION')
             OR (p.prosecdef AND has_function_privilege(p.oid,'EXECUTE'))))""",
        (list(SCHEMAS),),
    ):
        refuse("Backup login owns an application function or can execute definer authority.")
    # PostgreSQL must fail the dump rather than quietly filter protected rows.
    connection.execute("SET LOCAL row_security=off")
    return bypass


def create(path):
    if path.exists() or path.is_symlink():
        raise FileExistsError("Archive path already exists.")
    recipient = os.environ.get("HOOKSTRIDE_BACKUP_AGE_RECIPIENT", "")
    if not recipient.startswith("age1"):
        refuse("Configure the public age recipient; keep the identity offline.")
    require_tls_parameters("HOOKSTRIDE_SOURCE_DATABASE_URL")
    env = archive.client_environment("HOOKSTRIDE_SOURCE_DATABASE_URL")
    # Keep the same read-only repeatable-read inventory/privilege snapshot
    # open while pg_dump imports it. Both schemas have one consistent export.
    with checks.database("HOOKSTRIDE_SOURCE_DATABASE_URL") as source:
        system_id = source_identity(source)
        bypass = ensure_backup_reader(source)
        inventory = require_complete_scope(source)
        snapshot = source.execute("SELECT pg_export_snapshot()").fetchone()[0]
        if not re.fullmatch(r"[0-9A-Fa-f-]{1,80}", snapshot):
            refuse("Unexpected PostgreSQL snapshot identity.")
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        dump = None
        try:
            with os.fdopen(descriptor, "wb") as encrypted:
                dump = subprocess.Popen(
                    ["pg_dump", "--format=custom", "--schema=public",
                     "--schema=hookstride_data", "--no-owner", "--no-acl",
                     "--lock-wait-timeout=30s", f"--snapshot={snapshot}"],
                    env=env, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                )
                try:
                    subprocess.run(
                        ["age", "--encrypt", "--recipient", recipient],
                        stdin=dump.stdout, stdout=encrypted, stderr=subprocess.DEVNULL,
                        env=archive.base_environment(), timeout=900, check=True,
                    )
                    dump.stdout.close()
                    if dump.wait(timeout=10):
                        refuse("Full PostgreSQL dump failed; incomplete archive removed.")
                finally:
                    if dump.poll() is None:
                        dump.kill()
                        dump.wait()
                encrypted.flush()
                os.fsync(encrypted.fileno())
            archive.require_encrypted(path)
            return {"encrypted": True, "scope": list(SCHEMAS), "same_snapshot": True,
                    "tables": {name: len(rows) for name, rows in inventory.items()},
                    "source_system_identifier": system_id, "existing_rls_bypass": bypass,
                    "bytes": path.stat().st_size, "sha256": archive.fingerprint(path)}
        except BaseException:
            path.unlink(missing_ok=True)
            raise


def target_guard():
    expected = os.environ.get("HOOKSTRIDE_FULL_RECOVERY_DATABASE", "")
    expected_id = os.environ.get("HOOKSTRIDE_FULL_TARGET_SYSTEM_IDENTIFIER", "")
    source_id = os.environ.get("HOOKSTRIDE_FULL_SOURCE_SYSTEM_IDENTIFIER", "")
    if not re.fullmatch(r"hookstride_full_restore_[a-z0-9_]{1,32}", expected):
        refuse("Choose an explicitly isolated full recovery database name.")
    if not SYSTEM_ID.fullmatch(expected_id) or not SYSTEM_ID.fullmatch(source_id) or (
        expected_id == source_id
    ):
        refuse("Distinct independently verified source and recovery instance pins are required.")
    # Both substitutions are tightly constrained ASCII above. This same SQL
    # runs inside the actual restore transaction, not merely a prior session.
    return f"""
    SELECT pg_advisory_xact_lock(
        hashtextextended('hookstride-full-restore:'||current_database(),0));
    DO $full_guard$
    DECLARE owner_oid oid;
    BEGIN
        SELECT oid INTO owner_oid FROM pg_roles WHERE rolname=current_user;
        IF current_database()<>'{expected}' OR current_user<>session_user
           OR current_user<>'hookstride_full_restore'
           OR (SELECT system_identifier::text FROM pg_control_system())<>'{expected_id}'
           OR NOT EXISTS(SELECT FROM pg_stat_ssl WHERE pid=pg_backend_pid() AND ssl)
           OR NOT EXISTS(SELECT FROM pg_database d JOIN pg_roles r ON d.datdba=r.oid
               WHERE d.datname=current_database() AND d.datconnlimit=1 AND r.oid=owner_oid
                 AND r.rolcanlogin AND NOT r.rolsuper AND NOT r.rolcreatedb
                 AND NOT r.rolcreaterole AND NOT r.rolreplication AND NOT r.rolbypassrls) THEN
            RAISE EXCEPTION 'exact isolated recovery owner/instance/connection limit differs';
        END IF;
        IF EXISTS(SELECT FROM pg_roles r WHERE r.oid<>owner_oid AND
          ((r.rolname<>'pg_database_owner' AND pg_has_role(owner_oid,r.oid,'MEMBER')) OR
           (NOT r.rolsuper AND pg_has_role(r.oid,owner_oid,'MEMBER')))) THEN
            RAISE EXCEPTION 'recovery owner role membership is unsafe';
        END IF;
        IF EXISTS(SELECT FROM pg_stat_activity WHERE datname=current_database()
              AND backend_type='client backend' AND pid<>pg_backend_pid())
           OR EXISTS(SELECT FROM pg_prepared_xacts WHERE database=current_database()) THEN
            RAISE EXCEPTION 'recovery database is in use';
        END IF;
        IF EXISTS(SELECT FROM pg_database d
            CROSS JOIN LATERAL aclexplode(coalesce(d.datacl,acldefault('d',d.datdba))) a
            WHERE d.datname=current_database() AND a.privilege_type='CONNECT'
              AND a.grantee<>d.datdba)
           OR EXISTS(SELECT FROM pg_roles r WHERE r.oid<>owner_oid AND r.rolcanlogin
              AND NOT r.rolsuper
              AND has_database_privilege(r.oid,current_database(),'CONNECT')) THEN
            RAISE EXCEPTION 'other effective recovery database connection access';
        END IF;
        IF EXISTS(SELECT FROM pg_namespace n WHERE left(n.nspname,3)<>'pg_'
              AND n.nspname NOT IN('information_schema','public'))
           OR NOT EXISTS(SELECT FROM pg_namespace n WHERE n.nspname='public'
              AND n.nspowner IN(owner_oid,'pg_database_owner'::regrole::oid)
              AND NOT EXISTS(SELECT FROM aclexplode(coalesce(n.nspacl,acldefault('n',n.nspowner))) a
                  WHERE a.grantee NOT IN(owner_oid,n.nspowner)))
           OR EXISTS(SELECT FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
              WHERE n.nspname='public' AND c.relkind IN('r','p','S','v','m','f'))
           OR EXISTS(SELECT FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace
              WHERE n.nspname='public')
           OR EXISTS(SELECT FROM pg_type t JOIN pg_namespace n ON n.oid=t.typnamespace
              WHERE n.nspname='public') THEN
            RAISE EXCEPTION 'recovery target public schema is occupied or has unsafe ACLs';
        END IF;
        IF NOT EXISTS(SELECT FROM pg_default_acl d WHERE d.defaclrole=owner_oid
            AND d.defaclnamespace=0 AND d.defaclobjtype='f'
            AND NOT EXISTS(SELECT FROM aclexplode(d.defaclacl) a WHERE a.grantee<>owner_oid))
           OR EXISTS(SELECT FROM pg_default_acl d WHERE d.defaclrole<>owner_oid
              OR EXISTS(SELECT FROM aclexplode(d.defaclacl) a WHERE a.grantee<>owner_oid)) THEN
            RAISE EXCEPTION 'recovery default ACLs are not private';
        END IF;
        IF EXISTS(SELECT FROM pg_extension WHERE extname<>'plpgsql')
           OR EXISTS(SELECT FROM pg_largeobject_metadata)
           OR EXISTS(SELECT FROM pg_event_trigger) OR EXISTS(SELECT FROM pg_publication) THEN
            RAISE EXCEPTION 'recovery database contains unsupported objects';
        END IF;
    END;
    $full_guard$;
    -- pg_restore schema-filtered SQL omits the namespace creation entry.
    -- The exact empty Go namespace is created under the restricted owner in
    -- this same guarded transaction, never in a prior connection.
    CREATE SCHEMA hookstride_data;
    """


def require_capacity(directory, key):
    value = os.environ.get(key, "")
    if not re.fullmatch(r"[1-9][0-9]{6,17}", value):
        refuse("Supply explicit bounded isolated recovery dump and SQL capacities in bytes.")
    available = shutil.disk_usage(directory).free
    limit = int(value)
    if available < limit + 8 * 1024 * 1024:
        refuse("Private recovery staging has insufficient configured capacity.")
    return limit


def run_bounded(command, output, maximum):
    # Operator image and hosted fixture are Linux. One output file cannot
    # exceed its independently selected tmpfs bound, including malicious
    # compressed expansion. No SQL is sent until both files are complete.
    def limit_file():
        resource.setrlimit(resource.RLIMIT_FSIZE, (maximum, maximum))

    result = subprocess.run(command, env=archive.base_environment(), stdout=output,
                            stderr=subprocess.DEVNULL, timeout=900, check=False,
                            preexec_fn=limit_file)
    if result.returncode:
        refuse("Full recovery decode/generation failed or exceeded its configured capacity.")


def prepare_catalog(binary_archive, listing):
    catalog = archive.run(["pg_restore", "--list", str(binary_archive)]).decode("utf-8")
    schemas = set()
    tables = {name: set() for name in SCHEMAS}
    data = {name: set() for name in SCHEMAS}
    for line in catalog.splitlines():
        if match := re.match(r"\d+;\s+\d+\s+\d+\s+SCHEMA\s+-\s+(\S+)\s+", line):
            schemas.add(match[1])
        if match := re.match(r"\d+;\s+\d+\s+\d+\s+TABLE( DATA)?\s+(\S+)\s+(\S+)", line):
            mapping = data if match[1] else tables
            if match[2] not in mapping:
                refuse("Archive catalog contains an unexpected application schema.")
            mapping[match[2]].add(match[3])
    if not {"hookstride_data"} <= schemas <= set(SCHEMAS):
        refuse("Archive does not contain the exact dual-schema scope.")
    for schema, required in (("public", checks.REQUIRED_TABLES), ("hookstride_data", GO_REQUIRED)):
        if not required <= tables[schema] or tables[schema] != data[schema]:
            refuse("Archive catalog is missing required table definitions or data entries.")
    listing.write_text("\n".join(
        line for line in catalog.splitlines()
        if not re.match(
            r"\d+;\s+\d+\s+\d+\s+SCHEMA\s+-\s+(public|hookstride_data)\s+", line,
        )
    ) + "\n")
    return tables


def restore(path, expected_sha256):
    if not expected_sha256 or not SHA256.fullmatch(expected_sha256):
        refuse("Supply the trusted full backup ciphertext SHA-256 receipt.")
    identity = os.environ.get("HOOKSTRIDE_BACKUP_AGE_IDENTITY_FILE", "")
    if not identity:
        refuse("Mount the separately recovered private age identity.")
    require_tls_parameters("HOOKSTRIDE_TARGET_DATABASE_URL")
    guard = target_guard()
    # A digest binds the exact authorized ciphertext, not merely anyone's age
    # public-recipient encryption. Spool ciphertext only while hashing.
    if path.is_symlink() or not stat.S_ISREG(path.stat().st_mode):
        refuse("Use an ordinary encrypted archive file.")
    encrypted_size = path.stat().st_size
    if shutil.disk_usage(path.parent).free < encrypted_size + 8 * 1024 * 1024:
        refuse("Insufficient private encrypted spool capacity.")
    with tempfile.TemporaryDirectory(dir=path.parent) as encrypted_folder:
        verified = Path(encrypted_folder) / "verified.age"
        digest = hashlib.sha256()
        copied = 0
        with path.open("rb") as source, verified.open("xb") as output:
            for chunk in iter(lambda: source.read(1024 * 1024), b""):
                copied += len(chunk)
                if copied > encrypted_size:
                    refuse("Encrypted archive changed during bounded copy.")
                digest.update(chunk)
                output.write(chunk)
        if copied != encrypted_size or not hmac.compare_digest(digest.hexdigest(), expected_sha256):
            refuse("Trusted full archive ciphertext fingerprint differs.")
        archive.require_encrypted(verified)
        with tempfile.TemporaryDirectory(dir=archive.recovery_directory()) as folder:
            directory = Path(folder)
            plaintext = directory / "recovery.dump"
            listing = directory / "restore.list"
            guard_file = directory / "guard.sql"
            restore_sql = directory / "restore.sql"
            dump_cap = require_capacity(directory, "HOOKSTRIDE_FULL_RECOVERY_MAX_DUMP_BYTES")
            with plaintext.open("xb") as output:
                run_bounded(["age", "--decrypt", "--identity", identity, str(verified)],
                            output, dump_cap)
            inventory = prepare_catalog(plaintext, listing)
            sql_cap = require_capacity(directory, "HOOKSTRIDE_FULL_RECOVERY_MAX_SQL_BYTES")
            with restore_sql.open("xb") as output:
                run_bounded([
                    "pg_restore", "--file=-", "--no-owner", "--no-acl", "--schema=public",
                    "--schema=hookstride_data", "--strict-names", "--use-list", str(listing),
                    str(plaintext),
                ], output, sql_cap)
            guard_file.write_text(guard)
            env = archive.client_environment("HOOKSTRIDE_TARGET_DATABASE_URL", restore=True)
            # psql runs both files in one connection and transaction. The
            # first file checks/leases the exact empty isolated instance in
            # that same transaction, before any archive statement can write.
            archive.run([
                "psql", "-X", "--no-password", "--single-transaction", "--set=ON_ERROR_STOP=1",
                "--file", str(guard_file), "--file", str(restore_sql),
            ], environment=env)
            with checks.database("HOOKSTRIDE_TARGET_DATABASE_URL") as target:
                if require_complete_scope(target) != inventory:
                    refuse("Restored table inventory differs from the exact encrypted catalog.")
    return {"restored": True, "scope": list(SCHEMAS), "single_transaction": True,
            "plaintext_used_private_tmpfs_only": True, "trusted_ciphertext_sha256": expected_sha256,
            "runtime_authorized": False}


def backup(folder):
    path = folder / (datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ-") + uuid.uuid4().hex
                     + ".full.dump.age")
    result = create(path)
    verified = archive.upload(path)
    if result["sha256"] != verified["sha256"]:
        refuse("Full archive upload receipt differs.")
    # Do not write the old public-only health marker or heartbeat.
    return {**result, **verified, "archive": path.name, "runtime_authorized": False}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation", choices=("create", "restore", "backup"))
    parser.add_argument("archive", type=Path)
    parser.add_argument("--expected-sha256")
    args = parser.parse_args(argv)
    try:
        if args.operation == "restore":
            result = restore(args.archive, args.expected_sha256)
        elif args.operation == "create":
            result = create(args.archive)
        else:
            result = backup(args.archive)
        print(json.dumps(result, sort_keys=True))
        return 0
    except checks.CheckFailed as exc:
        print(json.dumps({"passed": False, "reason": str(exc)}), file=sys.stderr)
    except Exception as exc:
        print(json.dumps({"passed": False, "error_type": type(exc).__name__}), file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
