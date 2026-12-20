"""Test explicitly scoped private publishing without exposing a dashboard source."""

import json
import os
from types import SimpleNamespace
from unittest.mock import Mock
from urllib.parse import unquote, urlsplit
from uuid import UUID, uuid4

import pytest
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from apps.controlplane.braintree_sandbox_publish import (
    published_sandbox_inbound,
    sandbox_binding,
)
from apps.controlplane.go_inbound_sync import sync_inbound_sources
from apps.ingress import native_setup

_KEY = bytes([37]) * 32
_NAMES = ("TARGET", "WORKSPACE", "PROJECT", "SOURCE", "ACTIVATION", "DESTINATION")


def _environment(*ids):
    return {
        "HOOKSTRIDE_BRAINTREE_SYNC_MODE": "sandbox-only",
        **{
            f"HOOKSTRIDE_BRAINTREE_{name}_ID": str(pk)
            for name, pk in zip(_NAMES, ids, strict=True)
        },
    }


def _decrypt(project, source, config):
    prefix = f"hookstride:go-inbound:v1:{project}:{source}".encode()
    return json.loads(AESGCM(_KEY).decrypt(config[:12], config[12:], prefix))


@pytest.fixture
def no_public_source(monkeypatch):
    lookup = Mock()
    lookup.return_value.exists.return_value = False
    monkeypatch.setattr(
        "apps.controlplane.braintree_sandbox_publish.IncomingSource.objects.filter", lookup,
    )
    return lookup


def _publish(cursor, env, *, workspace, project, destinations, initial=False):
    cfg = SimpleNamespace(inbound=(), destinations=destinations)
    return published_sandbox_inbound(
        cursor, config=cfg, workspace_id=workspace, project_id=project,
        inbound_key=_KEY, initial=initial, environ=env,
    )


def test_single_preregistered_binding_requires_committed_exact_scope(no_public_source):
    ids = [uuid4() for _ in _NAMES]
    target, workspace, project, source, activation, destination = ids
    env = _environment(*ids)
    cursor = Mock()
    cursor.fetchone.return_value = (True,)
    scope = {"workspace": workspace, "project": project, "destinations": [(destination, "test")]}
    assert not _publish(cursor, {}, **scope)
    assert not _publish(cursor, env, **scope, initial=True)
    assert not _publish(cursor, env, **{**scope, "workspace": uuid4()})
    assert not _publish(cursor, env, **{**scope, "project": uuid4()})
    assert not _publish(cursor, env, **{**scope, "destinations": [(uuid4(), "sibling")]})
    no_public_source.return_value.exists.return_value = True
    assert not _publish(cursor, env, **scope)
    cursor.execute.assert_not_called()
    no_public_source.return_value.exists.return_value = False
    assert sandbox_binding(env).source == source
    [(sealed_source, encrypted)] = _publish(cursor, env, **scope)
    assert sealed_source == source
    assert cursor.execute.call_args.args[1] == (project, workspace, activation, target, destination)
    payload = _decrypt(project, source, encrypted)
    assert payload == {
        "id": str(source), "project": str(project), "provider": "braintree",
        "braintree_workspace": str(workspace),
        "braintree_activation": str(activation),
        "routes": [{"event_pattern": "*", "destination": str(destination)}],
    }
    assert "braintree" not in native_setup.NATIVE_SETUP_PROVIDERS


def test_invalid_or_multiple_bindings_do_not_publish(no_public_source):
    ids = [uuid4() for _ in _NAMES]
    env = _environment(*ids)
    cursor = Mock()
    kw = {"workspace": ids[1], "project": ids[2], "destinations": [(ids[5], "test")]}
    for field_value in ("", "non-uuid", str(UUID(int=0)), str(ids[2]), f"{ids[3]},{uuid4()}"):
        invalid = {**env, "HOOKSTRIDE_BRAINTREE_SOURCE_ID": field_value}
        assert _publish(cursor, invalid, **kw) == ()
    cursor.execute.assert_not_called()


def test_braintree_private_publication_rechecks_real_go_target(no_public_source):
    dsn = os.environ.get("HOOKSTRIDE_DATA_PLANE_TEST_DATABASE_URL")
    if not dsn:
        pytest.skip("set the disposable loopback Go database URL first")
    location = urlsplit(dsn)
    assert location.hostname == "127.0.0.1"
    assert location.path == "/hookstride_data_plane_test"
    import psycopg

    project, workspace, source, activation, destination = (uuid4() for _ in range(5))
    # Ignore URL query overrides; force the actual host/database used by the fixture.
    with psycopg.connect(
        host="127.0.0.1", hostaddr="127.0.0.1", port=location.port or 5432,
        dbname="hookstride_data_plane_test",
        user=unquote(location.username or "postgres"), password=unquote(location.password or ""),
        sslmode="disable",
    ) as conn, conn.cursor() as cursor:
        cursor.execute(
            """SELECT id FROM hookstride_data.workspace_escrow_authority WHERE singleton""",
        )
        [target] = cursor.fetchone()
        cursor.execute(
            """INSERT INTO hookstride_data.projects (id,config_expires_at)
               VALUES(%s,clock_timestamp()+interval '5 min')""", (project,),
        )
        cursor.execute(
            """INSERT INTO hookstride_data.workspace_intake_projects(project_id,workspace_id)
               VALUES(%s,%s)""", (project, workspace),
        )
        cursor.execute(
            """INSERT INTO hookstride_data.managed_inbound_authority
                 (project_id, activation_id, expires_at, prepared_allocation_id)
               VALUES(%s,%s,clock_timestamp()+interval '5 min',%s)""",
            (project, activation, uuid4()),
        )
        cursor.execute(
            "INSERT INTO hookstride_data.destinations(id,project_id) VALUES(%s,%s)",
            (destination, project),
        )
        scope = {"workspace": workspace, "project": project,
                 "destinations": [(destination, "sandbox receiver")]}
        env = _environment(target, workspace, project, source, activation, destination)
        assert _publish(cursor, env, **scope) == ()
        cursor.execute(
            """UPDATE hookstride_data.managed_inbound_authority
               SET prepared_allocation_id=NULL WHERE project_id=%s""", (project,),
        )
        wrong_target = {**env, "HOOKSTRIDE_BRAINTREE_TARGET_ID": str(uuid4())}
        assert _publish(cursor, wrong_target, **scope) == ()
        cursor.execute(
            "UPDATE hookstride_data.destinations SET active=false WHERE id=%s", (destination,),
        )
        assert _publish(cursor, env, **scope) == ()
        cursor.execute(
            "UPDATE hookstride_data.destinations SET active=true WHERE id=%s", (destination,),
        )
        config = _publish(cursor, env, **scope)
        assert len(config) == 1 and config[0][0] == source
        assert sync_inbound_sources(cursor, project, config)
        cursor.execute(
            "SELECT config FROM hookstride_data.inbound_source_configs "
            "WHERE id=%s AND project_id=%s",
            (source, project),
        )
        [encrypted] = cursor.fetchone()
        assert _decrypt(project, source, encrypted)["braintree_activation"] == str(activation)
        cursor.execute(
            """UPDATE hookstride_data.managed_inbound_authority SET activation_id=%s
               WHERE project_id=%s""", (uuid4(), project),
        )
        assert _publish(cursor, env, **scope) == ()
        assert sync_inbound_sources(cursor, project, ())
        cursor.execute(
            "SELECT 1 FROM hookstride_data.inbound_source_configs WHERE id=%s", (source,),
        )
        assert cursor.fetchone() is None
        conn.rollback()
