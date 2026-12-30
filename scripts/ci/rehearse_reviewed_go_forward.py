"""Disposable exact Go forward manifest/SQL rollback rehearsal."""

import hashlib
import json
import os
import sys
from itertools import product
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.db import connection, transaction

from apps.controlplane.management.commands.production_expand_go_schema import (
    CATALOG_QUERIES,
    FILES,
    PROFILE,
    ROLE_NAMES,
    apply_exact,
    catalog_digest,
    inspect,
    profile_contract,
    validate_profile,
    verify_legacy_inventory,
)
from scripts.ops.production_go_forward_manifest import COMMAND_PATH, digest, source_bytes


def require(ok, message):
    if not ok:
        raise RuntimeError(message)


def section_digests(cursor):
    # Only canonical hashes of catalog metadata; no row data or credentials.
    result = []
    for query in CATALOG_QUERIES:
        if "%s" in query:
            cursor.execute(query, [list(ROLE_NAMES)])
        else:
            cursor.execute(query)
        result.append(digest(cursor.fetchall()))
    return result


def match_reviewed_acl(cursor):
    # Opt-in only for this exact owner-observed catalog rehearsal. Try the
    # narrow owner/public/backup ACL patterns; never normalize an ACL or
    # invent a match. All trial grants are disposable and transaction-bound.
    expected_pre = os.getenv("GO_REVIEWED_LIVE_PRE")
    expected_acl = os.getenv("GO_REVIEWED_LIVE_ACL")
    if not expected_pre and not expected_acl:
        return None
    require(expected_pre and expected_acl, "Incomplete observed catalog proof")
    base = catalog_digest(cursor)
    for owner_grant, backup_public, backup_go in product(
        ("", "CREATE", "USAGE", "USAGE, CREATE"),
        (False, True),
        ("", "USAGE", "USAGE+SELECT"),
    ):
        sid = transaction.savepoint()
        if owner_grant:
            cursor.execute({
                "CREATE": "GRANT CREATE ON SCHEMA public TO ci",
                "USAGE": "GRANT USAGE ON SCHEMA public TO ci",
                "USAGE, CREATE": "GRANT USAGE, CREATE ON SCHEMA public TO ci",
            }[owner_grant])
        if backup_public:
            cursor.execute("GRANT USAGE ON SCHEMA public TO hookstride_backup")
        if backup_go:
            cursor.execute("GRANT USAGE ON SCHEMA hookstride_data TO hookstride_backup")
        if backup_go == "USAGE+SELECT":
            cursor.execute("GRANT SELECT ON ALL TABLES IN SCHEMA hookstride_data "
                           "TO hookstride_backup")
        cursor.execute(CATALOG_QUERIES[4])
        acl = digest(cursor.fetchall())
        if acl == expected_acl:
            actual = catalog_digest(cursor)
            require(actual == expected_pre,
                    "Exact ACL matches but complete live pre catalog differs")
            transaction.savepoint_commit(sid)
            return {"matched": True, "owner_public": owner_grant,
                    "backup_public_usage": backup_public, "backup_go": backup_go,
                    "pre": actual, "acl": acl}
        transaction.savepoint_rollback(sid)
        require(catalog_digest(cursor) == base, "ACL trial leaked outside savepoint")
    return {"matched": False, "pre": base}


def run():
    require(os.getenv("RUNNER_ENVIRONMENT") == "github-hosted"
            and os.getenv("GITHUB_ACTIONS") == "true", "Disposable hosted fixture only")
    paths = [Path(os.environ["GO_TIMING_PROOF"]), Path(os.environ["GO_POSTURE_PROOF"])]
    with TemporaryDirectory() as temp:
        root = Path(temp)
        statements = []
        for checkout, entry in zip(paths, FILES, strict=True):
            source = checkout / entry["path"]
            destination = root / entry["path"]
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_bytes(source.read_bytes())
            statements.append(source_bytes(root, entry))

        with transaction.atomic(), connection.cursor() as cursor:
            cursor.execute("SELECT current_database(),session_user,id::text "
                           "FROM hookstride_data.workspace_escrow_authority WHERE singleton")
            database, role, pin = cursor.fetchone()
            protocol_proof = os.getenv("HOST_TESTING_PLAN_PROTOCOL_PROOF") == "1"
            expected_database = "hookstride" if protocol_proof else "hookstride_production_fixture"
            require(database == expected_database and role == "ci", "Wrong disposable bootstrap")
            cursor.execute("SELECT count(*) FROM hookstride_data.projects")
            require(cursor.fetchone() == (0,), "Bootstrap fixture is not empty")
            cursor.execute("SET LOCAL search_path=pg_catalog")
            verify_legacy_inventory(cursor)
            acl_match = match_reviewed_acl(cursor)
            before = catalog_digest(cursor)
            before_sections = section_digests(cursor)
            # Same-name RLS policy expression, view, sequence/namespace rights and
            # explicit grant-option drift must all change the exact digest.
            sid = transaction.savepoint()
            cursor.execute("CREATE POLICY fixture_policy ON hookstride_data.projects USING(false)")
            restrictive = catalog_digest(cursor)
            cursor.execute("ALTER POLICY fixture_policy ON hookstride_data.projects USING(true)")
            require(catalog_digest(cursor) != restrictive, "Same-name permissive RLS drift hidden")
            transaction.savepoint_rollback(sid)
            sid = transaction.savepoint()
            cursor.execute("CREATE VIEW hookstride_data.fixture_view AS SELECT 1 AS value")
            old_view = catalog_digest(cursor)
            cursor.execute("CREATE OR REPLACE VIEW hookstride_data.fixture_view "
                           "AS SELECT 2 AS value")
            require(catalog_digest(cursor) != old_view, "Same-name view body drift hidden")
            transaction.savepoint_rollback(sid)
            sid = transaction.savepoint()
            cursor.execute("CREATE SEQUENCE hookstride_data.fixture_sequence")
            old_sequence = catalog_digest(cursor)
            cursor.execute("GRANT USAGE ON SEQUENCE hookstride_data.fixture_sequence "
                           "TO hookstride_prod_go_worker")
            require(catalog_digest(cursor) != old_sequence, "Sequence privilege drift hidden")
            transaction.savepoint_rollback(sid)
            sid = transaction.savepoint()
            cursor.execute("GRANT CREATE ON SCHEMA hookstride_data TO hookstride_prod_go_worker")
            require(catalog_digest(cursor) != before, "Worker schema CREATE drift hidden")
            try:
                verify_legacy_inventory(cursor)
            except ValueError:
                pass
            else:
                raise RuntimeError("Worker schema CREATE privilege accepted")
            transaction.savepoint_rollback(sid)
            sid = transaction.savepoint()
            cursor.execute("GRANT EXECUTE ON FUNCTION hookstride_data.api_event_stats(bytea) "
                           "TO hookstride_prod_go_api WITH GRANT OPTION")
            require(catalog_digest(cursor) != before, "Definer grant option drift hidden")
            try:
                verify_legacy_inventory(cursor)
            except ValueError:
                pass
            else:
                raise RuntimeError("API grant option accepted")
            transaction.savepoint_rollback(sid)
            require(catalog_digest(cursor) == before, "Drift fixtures changed base catalog")
            # Hash only actual installed reviewed SQL catalog, then reverse
            # the uncommitted isolated fixture. No production proof is made.
            sid = transaction.savepoint()
            for statement in statements:
                cursor.execute(statement)
            verify_legacy_inventory(cursor)
            after = catalog_digest(cursor)
            after_sections = section_digests(cursor)
            transaction.savepoint_rollback(sid)
            require(catalog_digest(cursor) == before, "Fixture rollback changed catalog")
            contract = profile_contract()
            command = Path(COMMAND_PATH).read_bytes()
            command_entry = {"path": COMMAND_PATH,
                "blob_sha": hashlib.sha1(b"blob "+str(len(command)).encode()+bytes([0])+command,
                                        usedforsecurity=False).hexdigest(),
                "source_sha256": hashlib.sha256(command).hexdigest()}
            manifest = validate_profile({
                "schema_version": 2, "profile": PROFILE,
                "role_profile": contract["role_profile"],
                "runtime_roles": contract["runtime_roles"],
                "api_before": contract["api_before"], "api_after": contract["api_after"],
                "semantic_contract_sha256": digest(contract), "candidate_command": command_entry,
                "old_revision": "a" * 40, "candidate_revision": "b" * 40,
                "database": database, "target_id": pin,
                "pre_catalog_sha256": before, "post_catalog_sha256": after,
                "compatibility_proof_sha256": "c" * 64,
                "files": list(FILES),
            })
            source_bytes(Path.cwd(), command_entry, command=True)
            require(inspect(cursor, manifest)["state"] == "pending", "No pre-state")
            for bad in ({**manifest, 'profile': 'unknown-future-v1'},
                        {**manifest, 'files': list(reversed(manifest['files']))},
                        {**manifest, 'files': manifest['files'][:1]},
                        {**manifest, 'api_after': manifest['api_after'][:-1]}):
                try:
                    validate_profile(bad)
                except ValueError:
                    pass
                else:
                    raise RuntimeError('Unknown or reordered candidate profile accepted')
            try:
                apply_exact(cursor, manifest, [statements[0]+' ', statements[1]])
            except ValueError:
                pass
            else:
                raise RuntimeError('Wrong SQL bytes accepted')
            # Wrong post-state must fail and roll back all SQL in the
            # caller's single atomic unit, not leave a partial install.
            try:
                with transaction.atomic():
                    apply_exact(cursor, {**manifest, "post_catalog_sha256": "d" * 64},
                                statements)
            except ValueError:
                pass
            else:
                raise RuntimeError("Wrong post-catalog accepted")
            require(catalog_digest(cursor) == before, "Failed apply left schema mutations")
            if protocol_proof:
                # Exercise the actual installed host Go report parser and
                # exact candidate SQL functions against this disposable DB.
                sys.path.insert(0, str(Path.cwd() / "scripts/ops"))
                import production_full_stack_host as host
                active = {"slot": "fixture-old", "revision": manifest["old_revision"]}
                candidate = {"revision": manifest["candidate_revision"]}
                slot = "fixture-new"
                def active_revision(selected, **kwargs):
                    return (active["revision"] if selected == active["slot"]
                            else candidate["revision"])
                def actual_report(args, timeout):
                    if "--apply-manifest" in args:
                        require(args[-1]==digest(manifest), "Host Go manifest changed")
                        result = apply_exact(cursor, manifest, statements)
                    else:
                        result = inspect(cursor, manifest)
                    return json.dumps(result, sort_keys=True, separators=(",", ":")).encode()
                wrong = {**inspect(cursor, manifest), "catalog_sha256": "0"*64}
                with (
                    patch.object(host, "_active_revision", side_effect=active_revision),
                    patch.object(host, "_docker",
                                 return_value=json.dumps(wrong).encode()) as refused,
                ):
                    try:
                        host.expand_candidate_go_schema(
                            active, candidate, slot, fresh=lambda: True,
                            private_network="fixture", manifest=manifest,
                        )
                    except ValueError:
                        pass
                    else:
                        raise RuntimeError("Host accepted incorrect Go catalog report")
                    require(refused.call_count==1, "Host attempted write after bad Go report")
                with (
                    patch.object(host, "_active_revision", side_effect=active_revision),
                    patch.object(host, "_docker", side_effect=actual_report),
                ):
                    host.expand_candidate_go_schema(active, candidate, slot, fresh=lambda: True,
                                                    private_network="fixture", manifest=manifest)
                print("PASS installed Go host report parser with real inspect/apply/post; "
                      "bad refused")
            else:
                require(apply_exact(cursor, manifest, statements)["state"] == "installed",
                        "Exact profile not applied")
            require(apply_exact(cursor, manifest, statements)["state"] == "installed",
                    "Exact completed profile not recognized")
            # Actual DB session identity demonstrates unchanged legacy API
            # inventory and new readiness still uncommissioned/no new grant.
            cursor.execute("SET SESSION AUTHORIZATION hookstride_prod_go_api")
            cursor.execute("SELECT hookstride_data.api_contract_ready(),"
                           "hookstride_data.api_contract_ready_v2()")
            require(cursor.fetchone() == (True, False), "Old/new exact readiness mismatch")
            cursor.execute("RESET SESSION AUTHORIZATION")
            # Old worker can still write previous column list under exact
            # original role while new columns stay null; no data rewritten.
            cursor.execute("""INSERT INTO hookstride_data.projects(id)
                VALUES('11000000-0000-4000-8000-000000000001');
                INSERT INTO hookstride_data.destinations(project_id,id)
                VALUES('11000000-0000-4000-8000-000000000001',
                       '22000000-0000-4000-8000-000000000001');
                INSERT INTO hookstride_data.events
                (id,project_id,destination_id,event_type,payload)
                VALUES('33000000-0000-4000-8000-000000000001',
                       '11000000-0000-4000-8000-000000000001',
                       '22000000-0000-4000-8000-000000000001','fixture.event','{}')""")
            cursor.execute("SET SESSION AUTHORIZATION hookstride_prod_go_worker")
            cursor.execute("""INSERT INTO hookstride_data.delivery_attempts
                (event_id,attempt_number,outcome,event_age_ms,internal_pre_dispatch_us)
                VALUES('33000000-0000-4000-8000-000000000001',1,'failed',1,1)""")
            cursor.execute("RESET SESSION AUTHORIZATION")
            cursor.execute("SELECT security_policy_version,observed_dns_us "
                           "FROM hookstride_data.delivery_attempts")
            require(cursor.fetchall() == [(None, None)], "Old worker fabricated observation")
            transaction.set_rollback(True)
    print("GO_FORWARD_ISOLATED_CATALOG " + json.dumps({
        "pre": before, "post": after, "pre_sections": before_sections,
        "post_sections": after_sections, "semantic_contract": digest(contract),
        "candidate_command": command_entry, "observed_acl_match": acl_match,
    }, sort_keys=True, separators=(",", ":")))
    print("PASS exact atomic Go schema; stale post-state rollback; old worker/API compatible")
