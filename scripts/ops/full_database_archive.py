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


def refuse(reason):
    raise checks.CheckFailed(reason)


def exists(connection, statement, params=()):
    return connection.execute(statement, params).fetchone()[0] is True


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
        AND NOT r.rolbypassrls)"""):
        refuse("Use the exact restricted Hookstride backup login.")
    if exists(connection, """SELECT EXISTS(SELECT FROM pg_roles r
        WHERE r.rolname<>current_user AND pg_has_role(current_user,r.oid,'MEMBER'))"""):
        refuse("The backup login inherits or can assume another role.")
    if exists(connection, """SELECT has_database_privilege(current_database(),'CREATE')
        OR EXISTS(SELECT FROM pg_namespace n WHERE n.nspname=ANY(%s)
           AND (has_schema_privilege(n.oid,'CREATE') OR NOT has_schema_privilege(n.oid,'USAGE')
                OR n.nspowner=(SELECT oid FROM pg_roles WHERE rolname=current_user)))""",
        (list(SCHEMAS),),
    ):
        refuse("The backup login has schema ownership/write or lacks schema read access.")
    if exists(connection, """SELECT EXISTS(SELECT FROM pg_class c JOIN pg_namespace n
        ON n.oid=c.relnamespace WHERE n.nspname=ANY(%s) AND c.relkind IN ('r','m','v','p','f')
        AND (c.relowner=(SELECT oid FROM pg_roles WHERE rolname=current_user)
             OR (c.relkind IN ('r','m') AND NOT has_table_privilege(c.oid,'SELECT'))
             OR has_table_privilege(c.oid,'INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER')
             OR has_any_column_privilege(c.oid,'INSERT,UPDATE,REFERENCES')
             OR c.relrowsecurity OR c.relforcerowsecurity))""", (list(SCHEMAS),)):
        refuse("Backup table access is incomplete, mutable, owned, or subject to RLS.")
    if exists(connection, """SELECT EXISTS(SELECT FROM pg_class c JOIN pg_namespace n
        ON n.oid=c.relnamespace WHERE n.nspname=ANY(%s) AND c.relkind='S'
        AND (NOT has_sequence_privilege(c.oid,'SELECT')
             OR has_sequence_privilege(c.oid,'USAGE,UPDATE')
             OR c.relowner=(SELECT oid FROM pg_roles WHERE rolname=current_user)))""",
        (list(SCHEMAS),),
    ):
        refuse("Backup sequence access is incomplete or can advance sequence state.")
    if exists(connection, """SELECT EXISTS(SELECT FROM pg_proc p JOIN pg_namespace n
        ON n.oid=p.pronamespace WHERE n.nspname=ANY(%s)
        AND (p.proowner=(SELECT oid FROM pg_roles WHERE rolname=current_user)
             OR (p.prosecdef AND has_function_privilege(p.oid,'EXECUTE'))))""",
        (list(SCHEMAS),),
    ):
        refuse("Backup login owns an application function or can execute definer authority.")
    # PostgreSQL must fail the dump rather than quietly filter protected rows.
    connection.execute("SET LOCAL row_security=off")


def create(path):
    if path.exists() or path.is_symlink():
        raise FileExistsError("Archive path already exists.")
    recipient = os.environ.get("HOOKSTRIDE_BACKUP_AGE_RECIPIENT", "")
    if not recipient.startswith("age1"):
        refuse("Configure the public age recipient; keep the identity offline.")
    env = archive.client_environment("HOOKSTRIDE_SOURCE_DATABASE_URL")
    # Keep the same read-only repeatable-read inventory/privilege snapshot
    # open while pg_dump imports it. Both schemas have one consistent export.
    with checks.database("HOOKSTRIDE_SOURCE_DATABASE_URL") as source:
        ensure_backup_reader(source)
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
                    "bytes": path.stat().st_size, "sha256": archive.fingerprint(path)}
        except BaseException:
            path.unlink(missing_ok=True)
            raise


def ensure_isolated_target(connection):
    expected = os.environ.get("HOOKSTRIDE_FULL_RECOVERY_DATABASE", "")
    if not re.fullmatch(r"hookstride_full_restore_[a-z0-9_]{1,32}", expected):
        refuse("Choose an explicitly isolated full recovery database name.")
    if not exists(connection, """SELECT current_database()=%s AND current_user=session_user
        AND EXISTS(SELECT FROM pg_database d JOIN pg_roles r ON d.datdba=r.oid
           WHERE d.datname=current_database() AND r.rolname=current_user
           AND NOT r.rolsuper AND NOT r.rolcreatedb AND NOT r.rolcreaterole
           AND NOT r.rolreplication AND NOT r.rolbypassrls)""", (expected,)):
        refuse("Isolated recovery database or restricted owner does not match.")
    if user_schemas(connection) != {"public"}:
        refuse("The empty recovery target must not have a Go or other user schema.")
    checks.ensure_empty_target(connection)
    if exists(connection, """SELECT EXISTS(SELECT FROM pg_stat_activity
          WHERE datname=current_database() AND backend_type='client backend'
          AND pid<>pg_backend_pid()) OR EXISTS(SELECT FROM pg_prepared_xacts
          WHERE database=current_database())"""):
        refuse("Recovery target has another client or prepared write.")
    if exists(connection, """SELECT EXISTS(SELECT FROM pg_database d
        CROSS JOIN LATERAL aclexplode(coalesce(d.datacl,acldefault('d',d.datdba))) a
        WHERE d.datname=current_database() AND a.privilege_type='CONNECT'
          AND a.grantee<>d.datdba)""") or exists(connection, """SELECT EXISTS(SELECT FROM pg_roles r
        WHERE r.rolname<>current_user AND r.rolcanlogin AND NOT r.rolsuper
        AND has_database_privilege(r.oid,current_database(),'CONNECT'))"""):
        refuse("Isolated recovery database must deny other effective application connections.")
    if not exists(connection, """SELECT EXISTS(SELECT FROM pg_default_acl d
        WHERE d.defaclrole=(SELECT oid FROM pg_roles WHERE rolname=current_user)
          AND d.defaclnamespace=0 AND d.defaclobjtype='f'
          AND NOT EXISTS(SELECT FROM aclexplode(d.defaclacl) a
             WHERE a.grantee<>d.defaclrole AND a.privilege_type='EXECUTE'))"""):
        refuse("Isolated restore owner must have private default function execution ACLs.")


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
        if not re.match(r"\d+;\s+\d+\s+\d+\s+SCHEMA\s+-\s+public\s+", line)
    ) + "\n")
    return tables


def restore(path, expected_sha256):
    if not expected_sha256 or not SHA256.fullmatch(expected_sha256):
        refuse("Supply the trusted full backup ciphertext SHA-256 receipt.")
    identity = os.environ.get("HOOKSTRIDE_BACKUP_AGE_IDENTITY_FILE", "")
    if not identity:
        refuse("Mount the separately recovered private age identity.")
    # A digest binds the exact authorized ciphertext, not merely anyone's age
    # public-recipient encryption. Spool ciphertext only, in a private local
    # directory, while hashing; never restore unverified plaintext.
    if path.is_symlink() or not stat.S_ISREG(path.stat().st_mode):
        refuse("Use an ordinary encrypted archive file.")
    with tempfile.TemporaryDirectory(dir=path.parent) as encrypted_folder:
        verified = Path(encrypted_folder) / "verified.age"
        digest = hashlib.sha256()
        with path.open("rb") as source, verified.open("xb") as output:
            for chunk in iter(lambda: source.read(1024 * 1024), b""):
                digest.update(chunk)
                output.write(chunk)
        if not hmac.compare_digest(digest.hexdigest(), expected_sha256):
            refuse("Trusted full archive ciphertext fingerprint differs.")
        archive.require_encrypted(verified)
        with tempfile.TemporaryDirectory(dir=archive.recovery_directory()) as folder:
            plaintext = Path(folder) / "recovery.dump"
            listing = Path(folder) / "restore.list"
            with plaintext.open("xb") as output:
                archive.run(["age", "--decrypt", "--identity", identity, str(verified)],
                            stdout=output)
            inventory = prepare_catalog(plaintext, listing)
            with checks.database("HOOKSTRIDE_TARGET_DATABASE_URL") as target:
                ensure_isolated_target(target)
            env = archive.client_environment("HOOKSTRIDE_TARGET_DATABASE_URL", restore=True)
            archive.run([
                "pg_restore", "--single-transaction", "--exit-on-error", "--no-owner", "--no-acl",
                "--schema=public", "--schema=hookstride_data", "--strict-names",
                "--dbname", env["PGDATABASE"], "--use-list", str(listing), str(plaintext),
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
