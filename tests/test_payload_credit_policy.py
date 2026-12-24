from django.test import SimpleTestCase

from apps.billing.payload_credit_policy import (
    LEGACY_PAYLOAD_UNIT_POLICY,
    SIZED_PAYLOAD_UNIT_POLICY,
    candidate_payload_credit_units,
)


class CandidatePayloadCreditPolicyTests(SimpleTestCase):
    def test_all_boundaries_and_legacy_terms(self):
        for count, units in (
            (0, 1), (1, 1), (65535, 1), (65536, 1), (65537, 2),
            (131072, 2), (131073, 3), (196608, 3), (196609, 4), (262144, 4),
        ):
            with self.subTest(bytes=count):
                self.assertEqual(
                    candidate_payload_credit_units(SIZED_PAYLOAD_UNIT_POLICY, count), units,
                )
                self.assertEqual(
                    candidate_payload_credit_units(LEGACY_PAYLOAD_UNIT_POLICY, count), 1,
                )

    def test_rejects_invalid_size_and_unknown_policy(self):
        for count in (-1, 262145, 2**63, False, 1.5, "1024", None):
            with self.subTest(bytes=count), self.assertRaises(ValueError):
                candidate_payload_credit_units(SIZED_PAYLOAD_UNIT_POLICY, count)
        with self.assertRaises(ValueError):
            candidate_payload_credit_units("unknown", 1)
