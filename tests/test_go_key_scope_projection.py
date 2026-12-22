"""Credential projection must preserve the exact grant and tenant identity."""

from unittest.mock import Mock
from uuid import uuid4

import pytest

from apps.api_keys.capabilities import scoped_go_digest
from apps.api_keys.scopes import ISSUABLE_PROJECT_SCOPES_V3
from apps.controlplane.go_project_sync import ProjectSyncConflict, sync_api_keys


def test_projection_preserves_scope_and_rejects_changed_target_identity():
    digest = b"k" * 32
    project_id = uuid4()
    cursor = Mock()
    cursor.rowcount = 1
    sync_api_keys(cursor, project_id, ((digest, None),), key_scopes={digest: ["events:read"]})
    query, params = cursor.executemany.call_args.args
    assert "api_keys.scopes IS NOT DISTINCT FROM EXCLUDED.scopes" in query
    assert params == [
        (scoped_go_digest(digest), project_id, ["events:read"], None, None, ["events:read"]),
    ]
    cursor.rowcount = 0
    with pytest.raises(ProjectSyncConflict, match="different scopes"):
        sync_api_keys(cursor, project_id, ((digest, None),), key_scopes={digest: None})


@pytest.mark.parametrize(
    "grants", [{}, {b"k" * 32: []}, {b"k" * 32: ["unknown"]}, {b"k" * 32: ["secrets:rotate"]},
               {b"k" * 32: ["usage:read", "alerts:read"]}],
)
def test_invalid_or_incomplete_projection_does_not_write(grants):
    cursor = Mock()
    with pytest.raises(ProjectSyncConflict, match="Invalid or incomplete"):
        sync_api_keys(cursor, uuid4(), ((b"k" * 32, None),), key_scopes=grants)
    cursor.executemany.assert_not_called()
    cursor.execute.assert_not_called()


def test_projection_preserves_full_canonical_public_scope_set():
    digest = b"x" * 32
    project = uuid4()
    cursor = Mock()
    cursor.rowcount = 1
    scopes = sorted(ISSUABLE_PROJECT_SCOPES_V3)
    sync_api_keys(cursor, project, ((digest, None),), key_scopes={digest: scopes})
    _, params = cursor.executemany.call_args.args
    assert params == [(scoped_go_digest(digest), project, scopes, None, None, scopes)]
