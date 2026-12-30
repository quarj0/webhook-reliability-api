"""Refresh a dedicated Neon recovery database, or archive the current primary.

Never run against an application-serving target. No schema changes are applied
automatically. The full refresh and verification are one target transaction.
"""
import argparse
import fcntl
import json
import os
import re
import stat
import sys
import tempfile
import time
from pathlib import Path

import psycopg
from psycopg import sql

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from scripts.ops import database_archive as archive
from scripts.ops import database_migration_check as checks

SOURCE = "HOOKSTRIDE_SOURCE_DATABASE_URL"
TARGET = "HOOKSTRIDE_NEON_SYNC_URL"


def require(condition, reason):
    if not condition:
        raise checks.CheckFailed(reason)


def endpoints():
    source = checks.connection_parameters(SOURCE)
    target = checks.connection_parameters(TARGET)
    ref = os.environ.get("HOOKSTRIDE_SYNC_SOURCE_PROJECT", "")
    require(re.fullmatch(r"[a-z0-9]{20}", ref),
            "Pin the Supabase production project reference.")
    host, user = source["host"], source["user"]
    require(host == f"db.{ref}.supabase.co" or
            (host.endswith(".pooler.supabase.com") and user.endswith("." + ref)),
            "Source does not match the pinned Supabase project.")
    require(target["host"].endswith(".neon.tech"),
            "Target must be an unpooled Neon endpoint.")
    require(target["host"] == os.environ.get("HOOKSTRIDE_SYNC_TARGET_HOST")
            and target["dbname"] == os.environ.get("HOOKSTRIDE_SYNC_TARGET_DATABASE"),
            "Target does not match the pinned Neon recovery endpoint and database.")
    return target


def relation(name):
    return sql.Identifier("public", name)


def normalized_integrity(db):
    constraints, indexes, views = checks.integrity_definitions(db)
    # PG18 stores named NOT NULL constraints in pg_constraint; earlier
    # versions expose nullability through columns(), checked separately.
    return ([row for row in constraints if not row[2].startswith("NOT NULL ")],
            indexes, views)


def guard_tables(db):
    require(not db.execute("""
        SELECT EXISTS (
          SELECT 1 FROM pg_constraint c
          WHERE c.connamespace = 'public'::regnamespace
          AND c.contype = 'f' AND (NOT c.condeferrable OR NOT c.convalidated)
        ) OR EXISTS (
          SELECT 1 FROM pg_trigger t JOIN pg_class c ON c.oid=t.tgrelid
          WHERE c.relnamespace = 'public'::regnamespace
          AND NOT t.tgisinternal AND t.tgenabled <> 'D'
        ) OR EXISTS (
          SELECT 1 FROM pg_attribute a JOIN pg_class c ON c.oid=a.attrelid
          WHERE c.relnamespace = 'public'::regnamespace
          AND a.attnum > 0 AND NOT a.attisdropped AND a.attgenerated <> ''
        ) OR EXISTS (
          SELECT 1 FROM pg_rewrite r JOIN pg_class c ON c.oid=r.ev_class
          WHERE c.relnamespace = 'public'::regnamespace AND c.relkind='r'
        ) OR EXISTS (
          SELECT 1 FROM pg_inherits i JOIN pg_class c ON c.oid=i.inhrelid
          JOIN pg_class p ON p.oid=i.inhparent
          WHERE c.relnamespace='public'::regnamespace
             OR p.relnamespace='public'::regnamespace
        )
    """).fetchone()[0],
        "Unsupported foreign keys, triggers, generated columns, rules or inheritance.")


def sequence_specs(db):
    return db.execute("""
        SELECT s.relname, t.relname, a.attname, q.seqincrement,
               q.seqmin, q.seqmax, q.seqcycle, q.seqstart, q.seqcache,
               q.seqtypid::regtype::text
        FROM pg_class s JOIN pg_sequence q ON q.seqrelid=s.oid
        LEFT JOIN pg_depend d ON d.classid='pg_class'::regclass
          AND d.objid=s.oid AND d.refclassid='pg_class'::regclass
          AND d.deptype IN ('a','i') AND d.refobjsubid>0
        LEFT JOIN pg_class t ON t.oid=d.refobjid
          AND t.relnamespace='public'::regnamespace
        LEFT JOIN pg_attribute a ON a.attrelid=t.oid
          AND a.attnum=d.refobjsubid AND NOT a.attisdropped
        WHERE s.relnamespace='public'::regnamespace
        ORDER BY s.relname
    """).fetchall()


def compatibility(source, target):
    objects = checks.ensure_source(source)
    require(objects == checks.ensure_source(target), "Application objects differ.")
    require(all(k in {"r", "S", "v"} for _, k in objects),
            "Unsupported application object type.")
    require(checks.columns(source) == checks.columns(target), "Columns differ.")
    require(normalized_integrity(source) == normalized_integrity(target),
            "Constraints, indexes or views differ.")
    guard_tables(source)
    guard_tables(target)
    # Require the same applied migration identities, not merely the same count.
    query = "SELECT app,name FROM public.django_migrations ORDER BY app,name"
    require(source.execute(query).fetchall() == target.execute(query).fetchall(),
            "Applied Django migrations differ; migrate the recovery schema separately.")
    specs = sequence_specs(source)
    require(specs == sequence_specs(target), "Sequence definitions differ.")
    tables = [name for name, kind in objects if kind == "r"]
    require(len(specs) == len({r[0] for r in specs}) ==
            sum(k == "S" for _, k in objects), "Unexpected sequence ownership.")
    require(all(t in tables and c and inc > 0 and not cycle
                for _, t, c, inc, _, _, cycle, *_ in specs),
            "Unsupported sequence ownership, direction or cycle.")
    return tables, specs


def session_settings(db):
    for statement in (
        "SET LOCAL row_security = off",
        "SET LOCAL TIME ZONE 'UTC'",
        "SET LOCAL DateStyle = 'ISO, YMD'",
        "SET LOCAL IntervalStyle = 'postgres'",
        "SET LOCAL bytea_output = 'hex'",
        "SET LOCAL extra_float_digits = 3",
        "SET LOCAL statement_timeout = '5min'",
        "SET LOCAL lock_timeout = '15s'",
    ):
        db.execute(statement)


def next_sequence_value(last, called, maximum, increment, lower, upper):
    value = max(last + increment if called else last,
                maximum + increment if maximum is not None else lower, lower)
    require(value <= upper, "Sequence exhausted; no refresh committed.")
    return value


def refresh(mode):
    params = endpoints()
    if mode != "check":
        require(os.environ.get("HOOKSTRIDE_SYNC_TARGET_DEDICATED") == "1",
                "Explicitly confirm that Neon is a private, dedicated recovery database.")
    params["options"] = ("-c default_transaction_read_only=on" if mode == "check"
                         else "-c default_transaction_read_only=off")
    with checks.database(SOURCE) as source, psycopg.connect(**params) as target:
        target.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, " +
                       ("READ ONLY" if mode == "check" else "READ WRITE"))
        require(target.pgconn.ssl_in_use, "Target TLS transport is required.")
        session_settings(source)
        session_settings(target)
        require(target.info.server_version // 10000 >= source.info.server_version // 10000,
                "Recovery PostgreSQL is older than production.")
        tables, specs = compatibility(source, target)
        require(all(source.execute(sql.SQL("SELECT EXISTS(SELECT 1 FROM {})").format(
            relation(name))).fetchone()[0] for name in ("auth_user", "webhooks_project")),
            "Source does not contain expected production users and projects.")
        if mode == "check":
            return {"compatible": True, "tables": len(tables),
                    "sequences": len(specs), "read_only": True}
        names = sql.SQL(", ").join(map(relation, tables))
        source.execute(sql.SQL("LOCK TABLE {} IN ACCESS SHARE MODE").format(names))
        target.execute(sql.SQL("LOCK TABLE {} IN ACCESS EXCLUSIVE MODE").format(names))
        require(compatibility(source, target) == (tables, specs),
                "Schema changed during preflight.")
        # RESTRICT is deliberate: external dependencies must fail, never cascade.
        target.execute(sql.SQL("TRUNCATE TABLE {} CONTINUE IDENTITY RESTRICT").format(names))
        target.execute("SET CONSTRAINTS ALL DEFERRED")
        columns = checks.columns(source)
        for name in tables:
            fields = sql.SQL(", ").join(sql.Identifier(row[1])
                                        for row in columns if row[0] == name)
            query = sql.SQL("COPY {} ({}) ").format(relation(name), fields)
            with (
                source.cursor().copy(query + sql.SQL("TO STDOUT")) as reader,
                target.cursor().copy(query + sql.SQL("FROM STDIN")) as writer,
            ):
                for block in reader:
                    writer.write(block)
        target.execute("SET CONSTRAINTS ALL IMMEDIATE")
        rows = 0
        for name in tables:
            before = checks.table_fingerprint(source, name)
            after = checks.table_fingerprint(target, name)
            require(before == after, "Snapshot row verification failed.")
            rows += before[0]
        for name, table, column, inc, lower, upper, *_ in specs:
            last, called = source.execute(
                sql.SQL("SELECT last_value,is_called FROM {}").format(relation(name))
            ).fetchone()
            maximum = target.execute(sql.SQL("SELECT max({}) FROM {}").format(
                sql.Identifier(column), relation(table))).fetchone()[0]
            value = next_sequence_value(last, called, maximum, inc, lower, upper)
            # ALTER ... RESTART is transactional; setval() is not.
            target.execute(sql.SQL("ALTER SEQUENCE {} RESTART WITH {}").format(
                relation(name), sql.Literal(value)))
        if mode == "rehearse":
            target.rollback()
        else:
            target.commit()
        return {"tables": len(tables), "rows": rows, "sequences": len(specs),
                "snapshot_verified": True, "committed": mode == "apply"}


LOCAL_RETENTION_SECONDS = 7 * 24 * 60 * 60
ARCHIVE_NAME = re.compile(r"[0-9]{8}T[0-9]{6}Z-[a-f0-9]{32}\.dump\.age")


def prune_local_archives(folder, latest, *, now=None):
    """Remove only aged, regular local archives with a verified remote copy."""
    require(ARCHIVE_NAME.fullmatch(latest), "Invalid latest archive name.")
    cutoff = (time.time() if now is None else now) - LOCAL_RETENTION_SECONDS
    removed = 0
    retained_unverified = 0
    for path in folder.iterdir():
        if path.name == latest or not ARCHIVE_NAME.fullmatch(path.name):
            continue
        try:
            before = path.lstat()
            if not stat.S_ISREG(before.st_mode) or before.st_mtime >= cutoff:
                continue
            archive.require_encrypted(path)
            with tempfile.TemporaryDirectory(dir=folder) as temp:
                remote = Path(temp) / path.name
                archive.fetch(remote)
                if archive.fingerprint(remote) != archive.fingerprint(path):
                    retained_unverified += 1
                    continue
            # Do not remove a file that changed while the remote was checked.
            after = path.lstat()
            if (before.st_ino, before.st_dev, before.st_size, before.st_mtime_ns) != (
                after.st_ino, after.st_dev, after.st_size, after.st_mtime_ns
            ):
                retained_unverified += 1
                continue
            path.unlink()
            removed += 1
        except Exception:
            # Local cleanup is best effort; never remove an unverifiable copy.
            retained_unverified += 1
    return {"retention_days": 7, "removed": removed,
            "retained_unverified": retained_unverified}


def backup_and_prune(folder):
    result = {"backup": archive.backup(folder)}
    require(result["backup"]["uploaded"] and result["backup"]["download_verified"],
            "Backup did not verify; local archives retained.")
    result["local_cleanup"] = prune_local_archives(folder, result["backup"]["archive"])
    return result


def archive_daily(folder):
    """Standalone verified backup of the configured source; no sync or target access."""
    with (folder / ".sync.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return backup_and_prune(folder)


def daily(folder):
    with (folder / ".sync.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        result = refresh("apply")
        result.update(backup_and_prune(folder))
        return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=["check", "rehearse", "apply", "daily", "archive-daily"])
    args = parser.parse_args()
    try:
        if args.mode == "archive-daily":
            result = archive_daily(Path("/backups"))
        elif args.mode == "daily":
            result = daily(Path("/backups"))
        else:
            result = refresh(args.mode)
        print(json.dumps(result, sort_keys=True))
        return 0
    except checks.CheckFailed as exc:
        print(json.dumps({"passed": False, "reason": str(exc)}), file=sys.stderr)
    except Exception as exc:
        # Driver exceptions can contain connection details or sensitive rows.
        print(json.dumps({"passed": False, "error_type": type(exc).__name__}), file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
