"""Pure SQL rendering tests; actual reset is tested only in disposable DB."""

import pytest
import render_same_database_legacy_reset as renderer


def args():
    return dict(
        cluster_pin="a" * 64,
        owner_oid=16385,
        catalog_sha="b" * 64,
        backup_sha="c" * 64,
        proof_sha="d" * 64,
        confirm=renderer.CONFIRM,
        fence=renderer.FENCE,
    )


def test_inventory_mode_cannot_reset():
    sql = renderer.render("inventory")
    assert "REPEATABLE READ, READ ONLY" in sql
    assert "DROP TABLE" not in sql and "LOCK TABLE" not in sql
    assert "authorizes_reset',false" in sql


def test_reset_scope_fixed_and_one_transaction():
    sql = renderer.render("reset", **args())
    assert sql.count("EXECUTE 'DROP TABLE") == 1
    drop = sql.split("EXECUTE 'DROP TABLE ", 1)[1].split(" RESTRICT'", 1)[0]
    assert drop.split(",") == ['public."' + n + '"' for n in renderer.TABLES]
    assert len(renderer.TABLES) == 51 and len(renderer.SEQUENCES) == 19
    for prohibited in ("DROP DATABASE", "DROP SCHEMA", "CASCADE", "TRUNCATE", "ALTER ROLE"):
        assert prohibited not in sql
    assert "current_database() <> 'hookstride'" in sql and "actual_database_oid <> 16384" in sql
    assert sql.count("other_sessions<>0") == 2
    assert sql.count("LOCK TABLE") == 1
    assert sql.rstrip().endswith("COMMIT;")


@pytest.mark.parametrize(
    "field",
    ["cluster_pin", "catalog_sha", "backup_sha", "proof_sha", "owner_oid", "confirm", "fence"],
)
def test_unreviewed_reset_refused(field):
    values = args()
    values[field] = "invalid'; DROP DATABASE hookstride; --"
    with pytest.raises(ValueError):
        renderer.render("reset", **values)

def test_exact_owner_rls_profile_is_checked_twice_not_altered():
    sql = renderer.render("reset", **args())
    assert len(renderer.RLS_TABLES) == 27
    assert set(renderer.RLS_TABLES) <= set(renderer.TABLES)
    assert sql.count("AND policies=0 AND row_security_tables=27 AND forced_rls_tables=0") == 2
    assert sql.count("AND enabled_rls_tables=expected_rls_tables") == 2
    assert "FILTER (WHERE relrowsecurity AND NOT relforcerowsecurity)" in sql
    assert "ALTER TABLE" not in sql
    assert "DISABLE ROW LEVEL SECURITY" not in sql
