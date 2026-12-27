"""A restore may change syntax, but must not weaken any named enum constraint."""

import pytest

from scripts.ops.database_migration_check import canonical_constraint

CHANNEL = ("alerts_projectalertchannel", "alert_channel_kind_valid")
RECOVERY = ("alerts_recoveryalertoutbox", "alert_recovery_kind_valid")


@pytest.mark.parametrize(
    ("identity", "column", "members"),
    [
        (CHANNEL, "kind", ("email", "webhook", "slack", "discord", "teams", "pagerduty")),
        (RECOVERY, "kind", ("circuit_opened", "delivery_recovered")),
        (("ingress_testingworkspacedestination", "testing_destination_signing_protocol"),
         "signing_protocol", ("legacy", "standard")),
        (("ingress_testingworkspaceroute", "testing_route_payload_format"),
         "payload_format", ("envelope", "raw", "mapped")),
        (("ingress_testingworkspacesimulationattempt", "testing_attempt_kind_valid"),
         "kind", ("retry", "manual", "auto_recovery", "auto_sweep")),
        (("webhooks_endpoint", "wh_endpoint_auto_replay_trigger_valid"),
         "auto_replay_trigger", ("successful_delivery", "scheduled_sweeps")),
        (("webhooks_endpoint", "wh_endpoint_signing_protocol_valid"),
         "signing_protocol", ("hookstride_hmac", "standard_webhooks")),
    ],
)
def test_only_equivalent_known_array_casts_match(identity, column, members):
    source = ", ".join(f"'{member}'::character varying" for member in members)
    restored = ", ".join(f"('{member}'::character varying)::text" for member in members)
    original = f"CHECK ((({column})::text = ANY ((ARRAY[{source}])::text[])))"
    expanded = f"CHECK ((({column})::text = ANY (ARRAY[{restored}])))"
    expected = (*identity, original)
    assert canonical_constraint(*identity, original) == expected
    assert canonical_constraint(*identity, expanded) == expected

    weakened = [
        expanded.replace(f"('{members[-1]}'::character varying)::text", "'other'::text"),
        expanded.replace(f", ('{members[-1]}'::character varying)::text", ""),
        expanded.replace("ARRAY[", "ARRAY['extra'::text, "),
        expanded.replace(" = ANY", " <> ANY"),
        expanded.replace(f"({column})", "(other_column)"),
        expanded + " NOT VALID",
        expanded + " NO INHERIT",
    ]
    for definition in weakened:
        assert canonical_constraint(*identity, definition) != expected
        assert canonical_constraint(*identity, definition) == (*identity, definition)

    for unknown in [(identity[0], "other_check"), ("other_table", identity[1])]:
        assert canonical_constraint(*unknown, expanded) == (*unknown, expanded)
