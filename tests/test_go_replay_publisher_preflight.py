"""Actual disposable staging replay catalog, role and target receipt proof."""

import os
import secrets
import subprocess
from pathlib import Path
from uuid import uuid4

import psycopg
import pytest
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo

from apps.controlplane.go_replay_publisher_preflight import (
    PUBLISHER_LOGIN,
    STAGING_DATABASE,
    ReplayPublisherIdentityError,
    replay_publisher_ready,
)

ROOT = Path(__file__).resolve().parents[1]
ROLES = ("hookstride_go_fleet_worker", "hookstride_go_fleet_legacy", PUBLISHER_LOGIN)


def render_install(owner, filename, target_id):
    result = subprocess.run(
        ["bash", str(ROOT / "deploy/go-staging" / filename), str(target_id)],
        check=True, capture_output=True, text=True, timeout=15,
    )
    # The original operator renderers emit a psql-only first line and an
    # ordinary transaction. Execute those same exact SQL bytes in the fixture.
    lines = result.stdout.splitlines(keepends=True)
    assert lines[0].strip() == r"\set ON_ERROR_STOP on"
    owner.execute("".join(lines[1:]))


@pytest.mark.skipif(
    os.environ.get("HOOKSTRIDE_REPLAY_PREFLIGHT_FIXTURE") != "1",
    reason="Requires a dedicated disposable PostgreSQL staging-name fixture",
)
def test_replay_publisher_absence_partial_and_exact_installed_role():
    assert os.environ.get("RUNNER_ENVIRONMENT") == "github-hosted"
    assert os.environ.get("GITHUB_ACTIONS") == "true"
    params = conninfo_to_dict(os.environ["HOOKSTRIDE_DATA_PLANE_TEST_DATABASE_URL"])
    assert params.get("host") == "127.0.0.1"
    assert params.get("user") == "postgres"
    assert params.get("dbname") == "hookstride_data_plane_test"
    assert params.get("sslmode") == "disable"

    admin_params = {**params, "dbname": "postgres"}
    staging_params = {**params, "dbname": STAGING_DATABASE}
    with psycopg.connect(**admin_params, autocommit=True) as admin:
        assert admin.execute(
            "SELECT 1 FROM pg_database WHERE datname=%s", (STAGING_DATABASE,),
        ).fetchone() is None
        assert admin.execute(
            "SELECT 1 FROM pg_roles WHERE rolname=ANY(%s)", (list(ROLES),),
        ).fetchone() is None
        admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(STAGING_DATABASE)))
        try:
            subprocess.run(
                [os.environ["HOOKSTRIDE_DATA_PLANE_TEST_BINARY"], "init-schema"],
                env={
                    **os.environ,
                    "HOOKSTRIDE_DATA_PLANE_DATABASE_URL": make_conninfo(**staging_params),
                },
                check=True, capture_output=True, timeout=60,
            )
            with psycopg.connect(**staging_params, autocommit=True) as owner:
                target_id = owner.execute(
                    "SELECT id FROM hookstride_data.workspace_escrow_authority WHERE singleton"
                ).fetchone()[0]
                render_install(owner, "render-fleet-bootstrap.sh", target_id)
                password = secrets.token_hex(24)
                owner.execute(
                    sql.SQL("ALTER ROLE {} PASSWORD {}").format(
                        sql.Identifier(PUBLISHER_LOGIN), sql.Literal(password),
                    )
                )
                with psycopg.connect(
                    **{**staging_params, "user": PUBLISHER_LOGIN, "password": password},
                    autocommit=True,
                ) as publisher:
                    # Polling-only deployments have the same restricted login
                    # but no replay function. No undefined_function is raised.
                    assert not replay_publisher_ready(publisher, target_id)
                    with pytest.raises(ReplayPublisherIdentityError):
                        replay_publisher_ready(owner, target_id)
                    render_install(owner, "render-auto-replay-install.sh", target_id)
                    assert replay_publisher_ready(publisher, target_id)
                    with pytest.raises(ReplayPublisherIdentityError):
                        replay_publisher_ready(publisher, uuid4())
                    assert publisher.execute(
                        "SELECT has_table_privilege(current_user,"
                        "'hookstride_data.events','SELECT,INSERT,UPDATE,DELETE')"
                    ).fetchone() == (False,)

                    # The target receipt alone cannot authorize a partial or
                    # drifted publisher; restoration uses the existing role.
                    owner.execute("""
                        REVOKE EXECUTE ON FUNCTION hookstride_data.publish_recovery_replay(
                            uuid,bigint,jsonb) FROM hookstride_go_fleet_publisher
                    """)
                    assert not replay_publisher_ready(publisher, target_id)
                    with pytest.raises(ReplayPublisherIdentityError):
                        replay_publisher_ready(publisher, uuid4())
                    owner.execute("""
                        GRANT EXECUTE ON FUNCTION hookstride_data.publish_recovery_replay(
                            uuid,bigint,jsonb) TO PUBLIC
                    """)
                    # PUBLIC-only access is never enough.
                    assert not replay_publisher_ready(publisher, target_id)
                    owner.execute("""
                        GRANT EXECUTE ON FUNCTION hookstride_data.publish_recovery_replay(
                            uuid,bigint,jsonb) TO hookstride_go_fleet_publisher
                    """)
                    # An explicit grant doesn't make the broader ACL acceptable.
                    assert not replay_publisher_ready(publisher, target_id)
                    owner.execute("""
                        REVOKE EXECUTE ON FUNCTION hookstride_data.publish_recovery_replay(
                            uuid,bigint,jsonb) FROM PUBLIC
                    """)
                    assert replay_publisher_ready(publisher, target_id)
                    owner.execute("""
                        GRANT EXECUTE ON FUNCTION hookstride_data.publish_recovery_replay(
                            uuid,bigint,jsonb) TO hookstride_go_fleet_legacy
                    """)
                    assert not replay_publisher_ready(publisher, target_id)
                    owner.execute("""
                        REVOKE EXECUTE ON FUNCTION hookstride_data.publish_recovery_replay(
                            uuid,bigint,jsonb) FROM hookstride_go_fleet_legacy
                    """)
                    assert replay_publisher_ready(publisher, target_id)
                    owner.execute("""
                        GRANT EXECUTE ON FUNCTION hookstride_data.publish_recovery_replay(
                            uuid,bigint,jsonb) TO hookstride_go_fleet_publisher WITH GRANT OPTION
                    """)
                    assert not replay_publisher_ready(publisher, target_id)
                    owner.execute("""
                        REVOKE GRANT OPTION FOR EXECUTE ON FUNCTION
                            hookstride_data.publish_recovery_replay(uuid,bigint,jsonb)
                        FROM hookstride_go_fleet_publisher
                    """)
                    assert replay_publisher_ready(publisher, target_id)
                    owner.execute("""
                        ALTER FUNCTION hookstride_data.publish_recovery_replay(uuid,bigint,jsonb)
                        RESET search_path
                    """)
                    assert not replay_publisher_ready(publisher, target_id)
                    owner.execute("""
                        ALTER FUNCTION hookstride_data.publish_recovery_replay(uuid,bigint,jsonb)
                        SET search_path = pg_catalog
                    """)
                    assert replay_publisher_ready(publisher, target_id)
        finally:
            # Only the exact fresh database and roles created in this isolated
            # service can be removed. No actual DEV target is ever contacted.
            admin.execute(sql.SQL("DROP DATABASE {}").format(sql.Identifier(STAGING_DATABASE)))
            for role in ROLES:
                admin.execute(sql.SQL("DROP ROLE IF EXISTS {}").format(sql.Identifier(role)))
