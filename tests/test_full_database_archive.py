"""Exact isolated PostgreSQL 18.7 + Go/Django + real age archive proof."""

import hashlib
import os
import re
import subprocess
from unittest.mock import patch

import psycopg
import pytest
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo

from scripts.ops import full_database_archive as full

SOURCE = "hookstride_full_backup_fixture"
TARGET = "hookstride_full_restore_fixture"
BACKUP = "hookstride_backup"
OWNER = "hookstride_full_restore"
PASSWORD = "synthetic-fixture-only"
PROJECT = "10000000-0000-4000-8000-000000000001"
DESTINATION = "10000000-0000-4000-8000-000000000002"
EVENT = "10000000-0000-4000-8000-000000000003"
WORKSPACE = "10000000-0000-4000-8000-000000000004"
ALLOCATION = "10000000-0000-4000-8000-000000000005"
SOURCE_ID = "10000000-0000-4000-8000-000000000006"
SECRET = "synthetic-backup-payload-not-a-real-customer-secret"


def test_full_restore_rejects_missing_trusted_ciphertext_digest(tmp_path):
    with pytest.raises(full.checks.CheckFailed, match="trusted full backup"):
        full.restore(tmp_path / "unknown.age", "")


def test_full_archive_catalog_refuses_public_only_before_target(tmp_path):
    with (
        patch.object(full.archive, "run", return_value=b"1; 0 0 SCHEMA - public owner\n"),
        pytest.raises(full.checks.CheckFailed, match="dual-schema"),
    ):
        full.prepare_catalog(tmp_path / "fixture.dump", tmp_path / "catalog")


def dsn_from(admin, **changes):
    return make_conninfo(**(conninfo_to_dict(admin) | changes))


def canonical_constraint(definition):
    # PostgreSQL 18 deparses a varchar literal array casts differently after
    # pg_dump/restore reparses the SQL. Normalize only the observed equivalent
    # constant-array form, preserving every literal, order and surrounding
    # expression, and compare all other definitions byte-for-byte.
    literal = r"'[a-z0-9_]+'::character varying"
    pattern = rf"\(\(ARRAY\[({literal}(?:, {literal})*)\]\)::text\[\]\)"
    return re.sub(
        pattern,
        lambda match: "(ARRAY[" + ", ".join(
            f"({item})::text" for item in match[1].split(", ")
        ) + "])",
        definition,
    )


def test_constraint_equivalence_is_narrow_and_preserves_literals():
    original = "CHECK (((kind)::text = ANY ((ARRAY['email'::character varying])::text[])))"
    reparsed = "CHECK (((kind)::text = ANY (ARRAY[('email'::character varying)::text])))"
    assert canonical_constraint(original) == canonical_constraint(reparsed)
    changed = reparsed.replace("email", "slack")
    assert canonical_constraint(original) != canonical_constraint(changed)
    assert canonical_constraint(original) != canonical_constraint(reparsed.replace("ANY", "ALL"))
    assert canonical_constraint("CHECK (units >= 1)") != canonical_constraint("CHECK (units >= 2)")


def actual_fingerprint(dsn):
    """Synthetic fixture only; never emit values or per-table fingerprints."""
    result = {}
    with psycopg.connect(dsn) as connection:
        connection.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        rows = connection.execute(
            "SELECT n.nspname,c.relname,c.relkind FROM pg_class c JOIN pg_namespace n "
            "ON n.oid=c.relnamespace WHERE n.nspname=ANY(%s) AND c.relkind IN ('r','S') "
            "ORDER BY n.nspname,c.relname", (list(full.SCHEMAS),),
        ).fetchall()
        for schema, name, kind in rows:
            identifier = sql.Identifier(schema, name)
            if kind == "S":
                result[schema, name, kind] = connection.execute(
                    sql.SQL("SELECT last_value,is_called FROM {}").format(identifier),
                ).fetchone()
                continue
            digest = hashlib.sha256()
            count = 0
            with connection.cursor(name="fixture_rows") as cursor:
                cursor.execute(sql.SQL(
                    'SELECT row_to_json(t)::text FROM {} t '
                    'ORDER BY row_to_json(t)::text COLLATE "C"',
                ).format(identifier))
                for (row,) in cursor:
                    encoded = row.encode()
                    count += 1
                    digest.update(len(encoded).to_bytes(8, "big"))
                    digest.update(encoded)
            result[schema, name, kind] = (count, digest.hexdigest())
        result["functions"] = connection.execute(
            "SELECT n.nspname,p.proname,pg_get_functiondef(p.oid) FROM pg_proc p "
            "JOIN pg_namespace n ON n.oid=p.pronamespace WHERE n.nspname=ANY(%s) "
            "AND p.prokind IN ('f','p') ORDER BY n.nspname,p.proname,pg_get_functiondef(p.oid)",
            (list(full.SCHEMAS),),
        ).fetchall()
        result["constraints"] = [
            (*row[:-1], canonical_constraint(row[-1]))
            for row in connection.execute(
                "SELECT n.nspname,c.relname,k.conname,k.contype,k.convalidated,"
                "k.condeferrable,k.condeferred,pg_get_constraintdef(k.oid) FROM pg_constraint k "
                "JOIN pg_class c ON c.oid=k.conrelid JOIN pg_namespace n ON n.oid=c.relnamespace "
                "WHERE n.nspname=ANY(%s) ORDER BY n.nspname,c.relname,k.conname",
                (list(full.SCHEMAS),),
            )
        ]
    return result


def keypair(folder, name):
    identity = folder / name
    subprocess.run(["age-keygen", "--output", str(identity)], capture_output=True, check=True)
    recipient = subprocess.run(["age-keygen", "-y", str(identity)], capture_output=True,
                               check=True, text=True).stdout.strip()
    return identity, recipient


def assert_empty(admin_target):
    with psycopg.connect(admin_target) as connection:
        assert connection.execute("SELECT to_regnamespace('hookstride_data') IS NULL").fetchone()[0]
        assert not full.checks.public_objects(connection)


@pytest.mark.skipif(not os.environ.get("HOOKSTRIDE_FULL_ARCHIVE_FIXTURE_ADMIN"),
                    reason="requires actual isolated PostgreSQL 18.7 and age fixture")
def test_real_full_archive_snapshot_restore_and_restricted_reader(tmp_path, monkeypatch):
    admin = os.environ["HOOKSTRIDE_FULL_ARCHIVE_FIXTURE_ADMIN"]
    params = conninfo_to_dict(admin)
    assert params["host"] == "127.0.0.1" and params["dbname"] == SOURCE
    assert params["port"] == "55432" and params["sslmode"] == "verify-full"
    target_admin = os.environ["HOOKSTRIDE_FULL_ARCHIVE_FIXTURE_TARGET_ADMIN"]
    target_params = conninfo_to_dict(target_admin)
    assert target_params["host"] == "127.0.0.1" and target_params["port"] == "55433"
    assert target_params["sslmode"] == "verify-full"
    assert target_params["sslrootcert"] != params["sslrootcert"]
    admin_target = dsn_from(target_admin, dbname=TARGET)
    reader = dsn_from(admin, user=BACKUP, password=PASSWORD)
    target = dsn_from(target_admin, dbname=TARGET, user=OWNER, password=PASSWORD)
    with psycopg.connect(target_admin, autocommit=True) as connection:
        target_id = connection.execute(
            "SELECT system_identifier::text FROM pg_control_system()",
        ).fetchone()[0]
        connection.execute("CREATE ROLE hookstride_full_restore LOGIN NOINHERIT "
                           "PASSWORD 'synthetic-fixture-only'")
        connection.execute("CREATE DATABASE hookstride_full_restore_fixture "
                           "OWNER hookstride_full_restore CONNECTION LIMIT 1")
        connection.execute("REVOKE CONNECT ON DATABASE hookstride_full_restore_fixture FROM PUBLIC")
    with psycopg.connect(admin_target, autocommit=True) as connection:
        connection.execute("GRANT EXECUTE ON FUNCTION pg_catalog.pg_control_system() "
                           "TO hookstride_full_restore")
    with psycopg.connect(admin, autocommit=True) as connection:
        assert connection.info.server_version == 180007 and connection.pgconn.ssl_in_use
        assert connection.execute("SELECT current_database()").fetchone()[0] == SOURCE
        # Disposable-only fixture: does not provision real infrastructure.
        connection.execute("CREATE ROLE hookstride_backup LOGIN NOINHERIT "
                           "PASSWORD 'synthetic-fixture-only'")
        connection.execute("GRANT EXECUTE ON FUNCTION pg_catalog.pg_control_system() "
                           "TO hookstride_backup")
        source_id = connection.execute(
            "SELECT system_identifier::text FROM pg_control_system()",
        ).fetchone()[0]
        assert source_id != target_id
        connection.execute("GRANT USAGE ON SCHEMA public TO hookstride_backup")
        connection.execute("GRANT SELECT ON ALL TABLES IN SCHEMA public TO hookstride_backup")
        connection.execute("GRANT SELECT ON ALL SEQUENCES IN SCHEMA public TO hookstride_backup")
        connection.execute("INSERT INTO hookstride_data.projects(id) VALUES(%s)", (PROJECT,))
        connection.execute("INSERT INTO hookstride_data.destinations(project_id,id) VALUES(%s,%s)",
                           (PROJECT, DESTINATION))
        connection.execute("INSERT INTO hookstride_data.api_keys(digest,project_id) VALUES(%s,%s)",
                           (bytes(32), PROJECT))
        connection.execute("INSERT INTO hookstride_data.workspace_intake_projects VALUES(%s,%s)",
                           (PROJECT, WORKSPACE))
        connection.execute("""INSERT INTO hookstride_data.workspace_intake_grants
            (workspace_id,month,allocation_id,allocation_epoch,allocated,expires_at)
            VALUES(%s,date_trunc('month',clock_timestamp())::date,%s,1,100,
                   clock_timestamp()+interval '10 minutes')""", (WORKSPACE, ALLOCATION))
        connection.execute("INSERT INTO hookstride_data.workspace_intake_grant_projects "
                           "(allocation_id,project_id) VALUES(%s,%s)", (ALLOCATION, PROJECT))
        connection.execute("INSERT INTO hookstride_data.monthly_usage VALUES"
                           "(%s,date_trunc('month',clock_timestamp())::date,7)", (PROJECT,))
        connection.execute("""INSERT INTO hookstride_data.events
            (id,project_id,destination_id,event_type,payload,idempotency_key)
            VALUES(%s,%s,%s,'fixture.backup',jsonb_build_object('fixture',%s::text),'stable-receipt')""",
                           (EVENT, PROJECT, DESTINATION, SECRET))
        connection.execute("INSERT INTO hookstride_data.delivery_outbox"
                           "(event_id,scope_project,scope_destination) VALUES(%s,%s,%s)",
                           (EVENT, PROJECT, DESTINATION))
        connection.execute("""INSERT INTO hookstride_data.acceptance_receipts
            (project_id,scope,idempotency_key,fingerprint,result)
            VALUES(%s,%s,'stable-receipt',%s,jsonb_build_array(jsonb_build_object('id',%s::text)))""",
                           (PROJECT, DESTINATION, bytes(32), EVENT))
        connection.execute("""INSERT INTO hookstride_data.inbound_receipts
            (project_id,source_id,external_id,fingerprint,routed)
            VALUES(%s,%s,'incoming-fixture',%s,0)""", (PROJECT, SOURCE_ID, bytes(32)))
        connection.execute("""CREATE TABLE public.full_backup_fixture(
            id serial PRIMARY KEY,project_id uuid REFERENCES hookstride_data.projects(id),
            secret text NOT NULL)""")
        connection.execute("INSERT INTO public.full_backup_fixture(project_id,secret) "
                           "VALUES(%s,%s)",
                           (PROJECT, SECRET))
        connection.execute("GRANT SELECT ON public.full_backup_fixture TO hookstride_backup")
        connection.execute("GRANT SELECT ON public.full_backup_fixture_id_seq TO hookstride_backup")
    with psycopg.connect(target, autocommit=True) as connection:
        connection.execute("REVOKE ALL ON SCHEMA public FROM PUBLIC")
        connection.execute("ALTER DEFAULT PRIVILEGES REVOKE EXECUTE ON FUNCTIONS FROM PUBLIC")
    identity, recipient = keypair(tmp_path, "fixture-age.key")
    wrong_identity, _ = keypair(tmp_path, "wrong-age.key")
    monkeypatch.setenv("HOOKSTRIDE_SOURCE_DATABASE_URL", reader)
    monkeypatch.setenv("HOOKSTRIDE_TARGET_DATABASE_URL", target)
    monkeypatch.setenv("HOOKSTRIDE_FULL_RECOVERY_DATABASE", TARGET)
    monkeypatch.setenv("HOOKSTRIDE_FULL_SOURCE_DATABASE", SOURCE)
    monkeypatch.setenv("HOOKSTRIDE_FULL_SOURCE_SYSTEM_IDENTIFIER", source_id)
    monkeypatch.setenv("HOOKSTRIDE_FULL_TARGET_SYSTEM_IDENTIFIER", target_id)
    monkeypatch.setenv("HOOKSTRIDE_FULL_RECOVERY_MAX_DUMP_BYTES", "67108864")
    monkeypatch.setenv("HOOKSTRIDE_FULL_RECOVERY_MAX_SQL_BYTES", "134217728")
    monkeypatch.setenv("HOOKSTRIDE_BACKUP_AGE_RECIPIENT", recipient)
    monkeypatch.setenv("HOOKSTRIDE_BACKUP_AGE_IDENTITY_FILE", str(identity))
    path = tmp_path / "fixture.full.dump.age"
    with pytest.raises(full.checks.CheckFailed):
        full.create(path)
    assert not path.exists()
    with psycopg.connect(admin, autocommit=True) as connection:
        connection.execute("GRANT USAGE ON SCHEMA hookstride_data TO hookstride_backup")
        connection.execute("GRANT SELECT ON ALL TABLES IN SCHEMA hookstride_data "
                           "TO hookstride_backup")
        connection.execute("GRANT SELECT ON ALL SEQUENCES IN SCHEMA hookstride_data "
                           "TO hookstride_backup")
        # Rehearse actual owner-only definer ACL boundary, not runtime grants.
        rows = connection.execute("""SELECT n.nspname,p.proname,
            pg_get_function_identity_arguments(p.oid)
            FROM pg_proc p JOIN pg_namespace n ON p.pronamespace=n.oid
            WHERE n.nspname=ANY(%s) AND p.prosecdef""", (list(full.SCHEMAS),)).fetchall()
        for schema, name, args in rows:
            connection.execute(sql.SQL("REVOKE EXECUTE ON FUNCTION {}({}) FROM PUBLIC").format(
                sql.Identifier(schema,name), sql.SQL(args),
            ))
        connection.execute("CREATE FUNCTION hookstride_data.fixture_definer() RETURNS integer "
                           "LANGUAGE sql SECURITY DEFINER SET search_path=pg_catalog AS 'SELECT 1'")
    with pytest.raises(full.checks.CheckFailed, match="definer"):
        full.create(path)
    assert not path.exists()
    with psycopg.connect(admin, autocommit=True) as connection:
        connection.execute("REVOKE EXECUTE ON FUNCTION hookstride_data.fixture_definer() "
                           "FROM PUBLIC")
        connection.execute("GRANT pg_read_all_data TO hookstride_backup")
    with pytest.raises(full.checks.CheckFailed, match="another role"):
        full.create(path)
    assert not path.exists()
    with psycopg.connect(admin, autocommit=True) as connection:
        connection.execute("REVOKE pg_read_all_data FROM hookstride_backup")
        connection.execute("ALTER TABLE public.full_backup_fixture ENABLE ROW LEVEL SECURITY")
    with pytest.raises(full.checks.CheckFailed, match="RLS"):
        full.create(path)
    assert not path.exists()
    with psycopg.connect(admin, autocommit=True) as connection:
        connection.execute("ALTER ROLE hookstride_backup BYPASSRLS")
    for grant, revoke in (
        ("GRANT SELECT ON public.full_backup_fixture TO hookstride_backup WITH GRANT OPTION",
         "REVOKE GRANT OPTION FOR SELECT ON public.full_backup_fixture FROM hookstride_backup"),
        ("GRANT SELECT(secret) ON public.full_backup_fixture "
         "TO hookstride_backup WITH GRANT OPTION",
         "REVOKE GRANT OPTION FOR SELECT(secret) ON public.full_backup_fixture "
         "FROM hookstride_backup"),
        ("GRANT SELECT ON public.full_backup_fixture_id_seq TO hookstride_backup WITH GRANT OPTION",
         "REVOKE GRANT OPTION FOR SELECT ON public.full_backup_fixture_id_seq "
         "FROM hookstride_backup"),
        ("GRANT USAGE ON SCHEMA public TO hookstride_backup WITH GRANT OPTION",
         "REVOKE GRANT OPTION FOR USAGE ON SCHEMA public FROM hookstride_backup"),
        ("GRANT CONNECT ON DATABASE hookstride_full_backup_fixture "
         "TO hookstride_backup WITH GRANT OPTION",
         "REVOKE GRANT OPTION FOR CONNECT ON DATABASE hookstride_full_backup_fixture "
         "FROM hookstride_backup"),
        ("GRANT TEMP ON DATABASE hookstride_full_backup_fixture "
         "TO hookstride_backup WITH GRANT OPTION",
         "REVOKE GRANT OPTION FOR TEMP ON DATABASE hookstride_full_backup_fixture "
         "FROM hookstride_backup"),
    ):
        with psycopg.connect(admin, autocommit=True) as connection:
            connection.execute(grant)
        with pytest.raises(full.checks.CheckFailed):
            full.create(path)
        assert not path.exists()
        with psycopg.connect(admin, autocommit=True) as connection:
            connection.execute(revoke)
    with psycopg.connect(reader, autocommit=True) as connection:
        assert connection.execute(
            "SELECT secret FROM public.full_backup_fixture",
        ).fetchone() == (SECRET,)
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            connection.execute("UPDATE hookstride_data.events SET payload='null'::jsonb")
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            connection.execute("SELECT hookstride_data.fixture_definer()")
    before = actual_fingerprint(admin)
    popen = subprocess.Popen
    changed = False

    def after_export(args, *a, **kw):
        nonlocal changed
        if args[0] == "pg_dump" and not changed:
            changed = True
            # One late committed transaction across both schemas. Explicit ID
            # avoids advancing the intentionally non-MVCC sequence counter.
            with psycopg.connect(admin) as connection:
                connection.execute("INSERT INTO public.full_backup_fixture(id,project_id,secret) "
                                   "VALUES(99,%s,'late')", (PROJECT,))
                connection.execute("INSERT INTO hookstride_data.inbound_receipts "
                                   "(project_id,source_id,external_id,fingerprint,routed) "
                                   "VALUES(%s,%s,'late',%s,0)", (PROJECT, SOURCE_ID, bytes(32)))
        return popen(args, *a, **kw)

    with patch.object(full.subprocess, "Popen", side_effect=after_export):
        receipt = full.create(path)
    assert changed and actual_fingerprint(admin) != before
    assert receipt["same_snapshot"] and receipt["scope"] == ["public", "hookstride_data"]
    assert SECRET.encode() not in path.read_bytes()
    with pytest.raises(full.checks.CheckFailed, match="fingerprint"):
        full.restore(path, "0" * 64)
    assert_empty(admin_target)
    monkeypatch.setenv("HOOKSTRIDE_BACKUP_AGE_IDENTITY_FILE", str(wrong_identity))
    with pytest.raises(full.checks.CheckFailed):
        full.restore(path, receipt["sha256"])
    assert_empty(admin_target)
    monkeypatch.setenv("HOOKSTRIDE_BACKUP_AGE_IDENTITY_FILE", str(identity))
    # Refuse occupied target and preserve its unrelated existing content.
    with psycopg.connect(target, autocommit=True) as connection:
        connection.execute("CREATE TABLE public.occupied_fixture(id int)")
        connection.execute("INSERT INTO public.occupied_fixture VALUES(1)")
    with pytest.raises(full.checks.CheckFailed, match="Database/archive operation failed"):
        full.restore(path, receipt["sha256"])
    with psycopg.connect(target, autocommit=True) as connection:
        assert connection.execute("SELECT id FROM public.occupied_fixture").fetchone() == (1,)
        connection.execute("DROP TABLE public.occupied_fixture")
    monkeypatch.setenv("HOOKSTRIDE_FULL_TARGET_SYSTEM_IDENTIFIER", source_id)
    with pytest.raises(full.checks.CheckFailed, match="Distinct"):
        full.restore(path, receipt["sha256"])
    monkeypatch.setenv("HOOKSTRIDE_FULL_TARGET_SYSTEM_IDENTIFIER", target_id)
    with psycopg.connect(target_admin, autocommit=True) as connection:
        connection.execute("CREATE ROLE fixture_intruder NOLOGIN")
        connection.execute("GRANT hookstride_full_restore TO fixture_intruder")
    with pytest.raises(full.checks.CheckFailed):
        full.restore(path, receipt["sha256"])
    assert_empty(admin_target)
    with psycopg.connect(target_admin, autocommit=True) as connection:
        connection.execute("REVOKE hookstride_full_restore FROM fixture_intruder")
        connection.execute("DROP ROLE fixture_intruder")
    # Fixture-only diagnostics. Production archive.run never emits raw SQL or
    # database errors. This wrapper runs only for the synthetic final restore
    # and exposes the first PostgreSQL error, without query/detail/context rows.
    original_run = full.archive.run

    def fixture_run(command, *, environment=None, stdout=subprocess.PIPE):
        if command[0] != "psql":
            return original_run(command, environment=environment, stdout=stdout)
        completed = subprocess.run(command, env=environment, stdout=stdout,
                                   stderr=subprocess.PIPE, timeout=900, check=False)
        if completed.returncode:
            errors = [
                line for line in completed.stderr.decode(errors="replace").splitlines()
                if line.startswith("psql:") and "ERROR:" in line
            ]
            pytest.fail("Synthetic guarded restore failed: " + " ".join(errors[:1]))
        return completed.stdout

    with patch.object(full.archive, "run", side_effect=fixture_run):
        result = full.restore(path, receipt["sha256"])
    assert result["restored"] and result["single_transaction"] and not result["runtime_authorized"]
    restored = actual_fingerprint(admin_target)
    assert restored.keys() == before.keys()
    differing = [key for key in before if restored[key] != before[key]]
    assert not differing, f"Restored synthetic fingerprint differs for {differing}"
    with psycopg.connect(target) as connection:
        assert connection.execute("SELECT consumed FROM hookstride_data.workspace_intake_grants "
                                  "WHERE allocation_id=%s", (ALLOCATION,)).fetchone() == (7,)
        assert connection.execute("SELECT relrowsecurity FROM pg_class "
                                  "WHERE oid='public.full_backup_fixture'::regclass").fetchone()[0]
        assert connection.execute(
            "SELECT secret FROM public.full_backup_fixture",
        ).fetchone() == (SECRET,)
        assert not connection.execute("SELECT EXISTS(SELECT FROM pg_roles "
                                      "WHERE rolname='hookstride_backup')").fetchone()[0]
