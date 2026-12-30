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
        (("destinations_destinationsecretchallenge", "dest_stepup_operation"),
         "operation", ("reveal", "rotate")),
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
        expanded.replace(restored, ", ".join(
            f"('{member}'::character varying)::text" for member in reversed(members)
        )),
        expanded.replace(f"({column})", "(other_column)"),
        expanded + " NOT VALID",
        expanded + " NO INHERIT",
    ]
    for definition in weakened:
        assert canonical_constraint(*identity, definition) != expected
        assert canonical_constraint(*identity, definition) == (*identity, definition)

    for unknown in [(identity[0], "other_check"), ("other_table", identity[1])]:
        assert canonical_constraint(*unknown, expanded) == (*unknown, expanded)


def test_enterprise_reference_and_status_both_preserved_in_exact_restore():
    identity = ("billing_workspaceenterprisecontract", "enterprise_contract_reference_status")
    original = (
        "CHECK (((NOT ((reference)::text = ''::text)) AND ((status)::text = ANY "
        "((ARRAY['approved'::character varying, 'revoked'::character varying, "
        "'superseded'::character varying])::text[]))))"
    )
    restored = (
        "CHECK (((NOT ((reference)::text = ''::text)) AND ((status)::text = ANY "
        "(ARRAY[('approved'::character varying)::text, ('revoked'::character varying)::text, "
        "('superseded'::character varying)::text]))))"
    )
    expected = (*identity, original)
    assert canonical_constraint(*identity, original) == expected
    assert canonical_constraint(*identity, restored) == expected

    for changed in (
        restored.replace("NOT ((reference)", "((reference)"),
        restored.replace(" AND ", " OR "),
        restored.replace("(reference)", "(other_reference)"),
        restored.replace(" = ''::text", " <> ''::text"),
        restored.replace("(status)", "(other_status)"),
        restored.replace("'revoked'", "'other'"),
        restored.replace(", ('superseded'::character varying)::text", ""),
        restored.replace("ARRAY[", "ARRAY['extra'::text, "),
        restored.replace(" = ANY", " <> ANY"),
        restored + " NOT VALID",
        restored + " NO INHERIT",
        restored + " NOT ENFORCED",
    ):
        assert changed != restored
        assert canonical_constraint(*identity, changed) == (*identity, changed)
        assert canonical_constraint(*identity, changed) != expected
    for unknown in [(identity[0], "other_check"), ("other_table", identity[1])]:
        assert canonical_constraint(*unknown, restored) == (*unknown, restored)


def test_stepup_attempt_bound_and_ordered_method_members_preserved():
    identity = ("destinations_destinationsecretchallenge", "dest_stepup_method_attempts")
    original = (
        "CHECK (((attempts <= 5) AND ((method)::text = ANY "
        "((ARRAY['totp'::character varying, 'email'::character varying])::text[]))))"
    )
    restored = (
        "CHECK (((attempts <= 5) AND ((method)::text = ANY "
        "(ARRAY[('totp'::character varying)::text, ('email'::character varying)::text]))))"
    )
    expected = (*identity, original)
    assert canonical_constraint(*identity, original) == expected
    assert canonical_constraint(*identity, restored) == expected
    for changed in (
        restored.replace("attempts <= 5", "attempts <= 6"),
        restored.replace("attempts <= 5", "attempts < 5"),
        restored.replace("attempts", "other_attempts"),
        restored.replace(" AND ", " OR "),
        restored.replace("(method)", "(other_method)"),
        restored.replace("'totp'", "'unknown'"),
        restored.replace(", ('email'::character varying)::text", ""),
        restored.replace(
            "('totp'::character varying)::text, ('email'::character varying)::text",
            "('email'::character varying)::text, ('totp'::character varying)::text",
        ),
        restored.replace(" = ANY", " <> ANY"),
        restored + " NOT VALID",
        restored + " NO INHERIT",
        restored + " NOT ENFORCED",
    ):
        assert changed != restored
        assert canonical_constraint(*identity, changed) == (*identity, changed)
        assert canonical_constraint(*identity, changed) != expected
    for unknown in [(identity[0], "other_check"), ("other_table", identity[1])]:
        assert canonical_constraint(*unknown, restored) == (*unknown, restored)
