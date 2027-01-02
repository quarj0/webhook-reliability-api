"""The production host accepts only an exact additive forward package."""

from pathlib import Path

from apps.controlplane.management.commands import production_expand_go_schema as schema
from scripts.ops.production_go_forward_manifest import forward_paths, source_bytes


def test_replay_upgrade_preserves_v3_and_adds_only_scoped_replay():
    root = Path(__file__).resolve().parents[1]
    previous = schema.profile_contract(schema.DASHBOARD_PROFILE)
    replay = schema.profile_contract(schema.REPLAY_PROFILE)
    assert replay["api_before"] == previous["api_after"]
    assert set(replay["api_after"]) == set(replay["api_before"]) | {
        "hookstride_data.api_dashboard_replay(bytea,uuid,uuid,uuid,boolean,uuid,uuid)",
    }
    assert replay["runtime_roles"] == previous["runtime_roles"]
    assert forward_paths(item["path"] for item in replay["files"]) == {
        "dataplane/production_dashboard_replay.sql",
    }
    for item in previous["files"] + replay["files"]:
        assert source_bytes(root, item)
