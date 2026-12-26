"""True restricted TCP logins and actual PostgreSQL project-lock expiry.

Clone only the empty bootstrapped CI database; never touch a serving database.
The original synthetic database and role passwords are restored before return.
"""

import os
import secrets
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from queue import Queue

import psycopg
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo

SOURCE = "hookstride_production_fixture"
CLONE = "hookstride_security_lock_fixture"
WORKER = "hookstride_prod_go_worker"
API = "hookstride_prod_go_api"
PROJECT = "11000000-0000-4000-8000-000000000001"
EVENT1 = "33000000-0000-4000-8000-000000000001"
EVENT2 = "33000000-0000-4000-8000-000000000002"
LEASE1 = "77000000-0000-4000-8000-000000000001"
LEASE2 = "77000000-0000-4000-8000-000000000002"
HANDOFF = "66000000-0000-4000-8000-000000000001"
DIGEST = bytes.fromhex("11" * 32)


def check(ok, message):
    if not ok:
        raise RuntimeError(message)


def record(dsn, event, lease, pid=None):
    with psycopg.connect(dsn) as db:
        if pid is not None:
            pid.put(db.info.backend_pid)
        db.execute("SELECT set_config('hookstride.delivery_epoch','1',true)")
        db.execute("SELECT set_config('hookstride.security_dispatch_lease',%s,true)", (lease,))
        db.execute(
            """INSERT INTO hookstride_data.delivery_attempts
               (event_id,attempt_number,outcome,event_age_ms,internal_pre_dispatch_us,
                security_policy_version)
               VALUES(%s,1,'failed',1,1,1)""",
            (event,),
        )


def main():
    base = conninfo_to_dict(os.environ["DATABASE_URL"])
    check(os.environ.get("RUNNER_ENVIRONMENT") == "github-hosted"
          and os.environ.get("GITHUB_ACTIONS") == "true"
          and base.get("host") == "127.0.0.1" and base.get("dbname") == SOURCE
          and base.get("user") == "ci", "Disposable hosted fixture only")
    clone = {**base, "dbname": CLONE}
    with psycopg.connect(make_conninfo(**base), autocommit=True) as admin:
        check(admin.execute("SELECT current_database(),session_user").fetchone()
              == (SOURCE, "ci"), "Wrong fixture identity")
        check(admin.execute("SELECT count(*) FROM hookstride_data.projects").fetchone() == (0,),
              "Fixture must be empty")
        check(admin.execute("SELECT count(*) FROM pg_authid WHERE rolname=ANY(%s) "
                            "AND rolpassword IS NOT NULL", ([WORKER, API],)).fetchone() == (0,),
              "Refusing existing configured role credentials")
        check(admin.execute("SELECT count(*) FROM pg_database WHERE datname=%s",
                            (CLONE,)).fetchone() == (0,), "Clone already exists")
        admin.execute(sql.SQL("CREATE DATABASE {} TEMPLATE {}").format(
            sql.Identifier(CLONE), sql.Identifier(SOURCE)))
        passwords = {role: secrets.token_hex(24) for role in (WORKER, API)}
        try:
            for role, password in passwords.items():
                admin.execute(sql.SQL("ALTER ROLE {} PASSWORD {}").format(
                    sql.Identifier(role), sql.Literal(password)))
            worker_dsn = make_conninfo(**{**clone, "user": WORKER, "password": passwords[WORKER]})
            api_dsn = make_conninfo(**{**clone, "user": API, "password": passwords[API]})
            owner_dsn = make_conninfo(**clone)
            with psycopg.connect(owner_dsn, autocommit=True) as db:
                db.execute(Path("dataplane/production_delivery_security_posture_draft.sql").read_text())
                db.execute(Path("scripts/ci/rehearse-production-security-posture-seed.sql").read_text())
                db.execute("GRANT EXECUTE ON FUNCTION "
                           "hookstride_data.api_delivery_security_posture(bytea,uuid,uuid) "
                           "TO hookstride_prod_go_api")
                db.execute("UPDATE hookstride_data.delivery_outbox SET "
                           "available_at=clock_timestamp()+interval '3 seconds' WHERE event_id=%s",
                           (EVENT1,))
            # Hold a real project lock. The actual worker TCP session must wait
            # on that specific blocking backend while its lease was still live.
            with psycopg.connect(owner_dsn) as holder, psycopg.connect(
                owner_dsn, autocommit=True,
            ) as observer, ThreadPoolExecutor(max_workers=1) as pool:
                holder.execute("SELECT id FROM hookstride_data.projects WHERE id=%s FOR UPDATE",
                               (PROJECT,))
                ids = Queue()
                future = pool.submit(record, worker_dsn, EVENT1, LEASE1, ids)
                try:
                    pid = ids.get(timeout=5)
                    deadline = time.monotonic() + 10
                    while time.monotonic() < deadline:
                        blocked = observer.execute(
                            "SELECT %s=ANY(pg_blocking_pids(%s))",
                            (holder.info.backend_pid, pid),
                        ).fetchone()[0]
                        live = observer.execute(
                            "SELECT available_at>clock_timestamp() FROM "
                            "hookstride_data.delivery_outbox WHERE event_id=%s", (EVENT1,),
                        ).fetchone()[0]
                        check(live, "Worker did not begin its actual lock wait before lease expiry")
                        if blocked:
                            break
                        time.sleep(.02)
                    else:
                        raise RuntimeError("Actual blocking lock was not observed")
                    while time.monotonic() < deadline:
                        if not observer.execute(
                            "SELECT available_at>clock_timestamp() FROM "
                            "hookstride_data.delivery_outbox WHERE event_id=%s", (EVENT1,),
                        ).fetchone()[0]:
                            break
                        time.sleep(.02)
                    else:
                        raise RuntimeError("Lease did not expire during actual lock wait")
                finally:
                    holder.commit()
                future.result(timeout=10)
            # A distinct still-current lease can attest with the exact same
            # genuine login. No worker direct read of attempts is added.
            record(worker_dsn, EVENT2, LEASE2)
            with psycopg.connect(owner_dsn) as db:
                rows = db.execute("SELECT event_id::text,security_policy_version "
                                  "FROM hookstride_data.delivery_attempts ORDER BY event_id",
                                  ).fetchall()
                check(rows == [(EVENT1, None), (EVENT2, 1)], "Expired wait falsely attested")
            with psycopg.connect(api_dsn) as db:
                check(db.execute("SELECT runtime_verification FROM "
                                 "hookstride_data.api_delivery_security_posture(%s,%s,%s)",
                                 (DIGEST, PROJECT, HANDOFF)).fetchone()
                      == ("recent_worker_observation",),
                      "Actual API role cannot read its own receipt")
                try:
                    db.execute("SELECT * FROM hookstride_data.delivery_attempts")
                except psycopg.errors.InsufficientPrivilege:
                    pass
                else:
                    raise RuntimeError("Actual API role can read receipt table directly")
        finally:
            for role in passwords:
                admin.execute(sql.SQL("ALTER ROLE {} PASSWORD NULL").format(sql.Identifier(role)))
            admin.execute(sql.SQL("DROP DATABASE {}").format(sql.Identifier(CLONE)))
    print("PASS actual restricted worker/API TCP logins; real lock wait expired lease rejected")


if __name__ == "__main__":
    main()
