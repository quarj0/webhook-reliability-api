"""Pooler/direct aliases must not hide an old writer during database cutover."""

import json
from unittest.mock import patch

from scripts.ops import database_inventory as inventory


def target(url):
    return inventory.fingerprint({"DATABASE_URL": url}, "fixture")


def test_supabase_direct_and_pooler_aliases_identify_same_database():
    assert target("postgresql://postgres:fixture@db.projectref.supabase.co/postgres") == target(
        "postgresql://postgres.projectref:fixture@aws-0-region.pooler.supabase.com:6543/postgres"
    )


def test_shared_supabase_pooler_host_does_not_merge_projects():
    assert target(
        "postgresql://postgres.projectone:fixture@aws-0-region.pooler.supabase.com/postgres"
    ) != target(
        "postgresql://postgres.projecttwo:fixture@aws-0-region.pooler.supabase.com/postgres"
    )


def test_neon_pooler_alias_keeps_database_identity():
    assert target("postgresql://owner:fixture@ep-example.aws.neon.tech/neondb") == target(
        "postgresql://reader:fixture@ep-example-pooler.aws.neon.tech/neondb"
    )
    assert target("postgresql://owner:fixture@ep-example.aws.neon.tech/otherdb") != target(
        "postgresql://owner:fixture@ep-example.aws.neon.tech/neondb"
    )


def test_old_alias_writer_is_reported_without_connection_details():
    def container(project, service, url):
        return {
            "Name": "/" + project + "-" + service,
            "Config": {
                "Labels": {"com.docker.compose.service": service},
                "Env": ["DATABASE_URL=" + url],
            },
        }

    current = "postgresql://postgres:private-fixture@db.projectref.supabase.co/postgres"
    old = "postgresql://postgres.projectref:private-fixture@aws-region.pooler.supabase.com/postgres"
    groups = {
        "selected": [
            container("selected", service, current)
            for service in ("api", "worker", "beat", "delivery-recovery")
        ],
        "old": [container("old", "worker", old)],
    }

    def docker(*args):
        if args[0] == "ps":
            return args[-1].rsplit("=", 1)[1]
        return json.dumps(groups[args[1]])

    with patch.object(inventory, "docker", side_effect=docker):
        result = inventory.inspect_projects(["selected", "old"], "selected")
    assert not result["safe_inventory"]
    assert result["outside_writer_containers"] == ["old-worker"]
    assert "private-fixture" not in json.dumps(result)
    assert "projectref" not in json.dumps(result)


def test_inventory_errors_do_not_expose_inspected_secrets(capsys):
    with patch.object(
        inventory, "inspect_projects", side_effect=RuntimeError("private-fixture-key")
    ):
        assert inventory.main(["--selected-project", "fixture"]) == 1
    assert "private-fixture-key" not in capsys.readouterr().out
