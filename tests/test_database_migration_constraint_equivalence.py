"""A restore may change syntax, but must not weaken any alert constraint."""

import pytest

from scripts.ops.database_migration_check import canonical_constraint

CHANNEL = ("alerts_projectalertchannel", "alert_channel_kind_valid")
RECOVERY = ("alerts_recoveryalertoutbox", "alert_recovery_kind_valid")


@pytest.mark.parametrize(
    ("identity", "members"),
    [
        (CHANNEL, ("email", "webhook", "slack", "discord", "teams", "pagerduty")),
        (RECOVERY, ("circuit_opened", "delivery_recovered")),
    ],
)
def test_only_equivalent_alert_array_casts_match(identity, members):
    source = ", ".join(f"'{member}'::character varying" for member in members)
    restored = ", ".join(f"('{member}'::character varying)::text" for member in members)
    original = f"CHECK (((kind)::text = ANY ((ARRAY[{source}])::text[])))"
    expanded = f"CHECK (((kind)::text = ANY (ARRAY[{restored}])))"
    expected = (*identity, original)
    assert canonical_constraint(*identity, original) == expected
    assert canonical_constraint(*identity, expanded) == expected

    weakened = [
        expanded.replace(f"('{members[-1]}'::character varying)::text", "'other'::text"),
        expanded.replace(f", ('{members[-1]}'::character varying)::text", ""),
        expanded.replace("ARRAY[", "ARRAY['extra'::text, "),
        expanded.replace(" = ANY", " <> ANY"),
        expanded.replace("(kind)", "(other_column)"),
        expanded + " NOT VALID",
        expanded + " NO INHERIT",
    ]
    for definition in weakened:
        assert canonical_constraint(*identity, definition) != expected
        assert canonical_constraint(*identity, definition) == (*identity, definition)

    for unknown in [(identity[0], "other_check"), ("other_table", identity[1])]:
        assert canonical_constraint(*unknown, expanded) == (*unknown, expanded)
