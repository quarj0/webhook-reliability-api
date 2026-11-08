"""Fail-closed raw-body signature contracts for supported incoming senders.

These deterministic tests do not require provider accounts, external requests,
live secrets or a database. Signatures are generated from the documented wire
formats and verified by the actual ingress verifier.
"""

import hashlib
import hmac
from types import SimpleNamespace
from unittest.mock import patch

from django.test import SimpleTestCase

from apps.ingress.verification import InvalidSignature, verify_signature

NOW = 1_800_000_000
BODY = (\n    b'{"id":"evt-contract-1","type":"booking.confirmed",'\n    b'"data":{"reference":"ref-42"}}'\n)
OTHER_BODY = BODY.replace(b"confirmed", b"cancelled")


def sender(kind, secret="test-only-strong-signing-secret"):
    return SimpleNamespace(provider=kind, get_signing_secret=lambda: secret)


def digest(secret, raw, algorithm=hashlib.sha256):
    return hmac.new(secret.encode(), raw, algorithm).hexdigest()


class IncomingSignatureContractTests(SimpleTestCase):
    def assert_verified(self, source, headers, body=BODY):
        verify_signature(source, headers, body)

    def assert_rejected(self, source, headers, body=BODY):
        with self.assertRaises(InvalidSignature):
            verify_signature(source, headers, body)

    @patch("apps.ingress.verification.time.time", return_value=NOW)
    def test_custom_timestamped_hmac_is_bound_to_exact_raw_body(self, _clock):
        source = sender("custom")
        stamp = str(NOW)
        headers = {
            "x-webhook-timestamp": stamp,
            "x-webhook-signature": "sha256=" + digest(
                source.get_signing_secret(), stamp.encode() + b"." + BODY
            ),
        }
        self.assert_verified(source, headers)
        self.assert_rejected(source, headers, OTHER_BODY)
        self.assert_rejected(source, {**headers, "x-webhook-signature": ""})
        self.assert_rejected(source, {**headers, "x-webhook-timestamp": ""})
        self.assert_rejected(source, {**headers, "x-webhook-timestamp": "not-a-time"})
        # Re-signing a stale timestamp remains invalid even if the HMAC is valid.
        old = str(NOW - 301)
        old_headers = {
            "x-webhook-timestamp": old,
            "x-webhook-signature": "sha256=" + digest(
                source.get_signing_secret(), old.encode() + b"." + BODY
            ),
        }
        self.assert_rejected(source, old_headers)

    def test_github_sha256_hmac_never_trusts_missing_or_modified_body(self):
        source = sender("github")
        headers = {
            "x-hub-signature-256": "sha256=" + digest(
                source.get_signing_secret(), BODY
            ),
        }
        self.assert_verified(source, headers)
        self.assert_rejected(source, headers, OTHER_BODY)
        self.assert_rejected(source, {})
        self.assert_rejected(source, {"x-hub-signature-256": "sha256=deadbeef"})
        # Unlike timestamped schemes, GitHub's signature has no built-in expiry;
        # replay protection is handled by raw-body deduplication elsewhere.

    @patch("apps.ingress.verification.time.time", return_value=NOW)
    def test_stripe_signed_timestamp_supports_multiple_v1_candidates(self, _clock):
        source = sender("stripe")
        stamp = str(NOW)
        valid = digest(source.get_signing_secret(), stamp.encode() + b"." + BODY)
        headers = {"stripe-signature": f"t={stamp},v1=bad,v0=unused,v1={valid}"}
        self.assert_verified(source, headers)
        self.assert_rejected(source, headers, OTHER_BODY)
        self.assert_rejected(source, {"stripe-signature": f"t={stamp},v1=deadbeef"})
        self.assert_rejected(source, {})
        self.assert_rejected(source, {"stripe-signature": f"t={NOW - 301},v1={valid}"})
        future = str(NOW + 301)
        self.assert_rejected(source, {
            "stripe-signature": (
                f"t={future},v1="
                + digest(source.get_signing_secret(), future.encode() + b"." + BODY)
            )
        })

    def test_paystack_legacy_hmac_sha512_accepts_only_correct_raw_body(self):
        source = sender("paystack", "sk_test_legacy-contract-only")
        headers = {
            "x-paystack-signature": digest(
                source.get_signing_secret(), BODY, hashlib.sha512
            )
        }
        self.assert_verified(source, headers)
        self.assert_rejected(source, headers, OTHER_BODY)
        self.assert_rejected(source, {})
        self.assert_rejected(source, {"x-paystack-signature": "0" * 128})

    @patch("apps.billing.signatures.time.time", return_value=NOW)
    def test_paystack_endpoint_secret_timestamp_contract(self, _clock):
        source = sender("paystack", "whsec_test-only-endpoint")
        stamp = str(NOW)
        valid = digest(
            source.get_signing_secret(),
            stamp.encode() + b"." + BODY,
            hashlib.sha512,
        )
        key_id = "whk_contract"
        headers = {
            "paystack-signature": f"t={stamp},v1={key_id}:{valid}",
        }
        self.assert_verified(source, headers)
        self.assert_rejected(source, headers, OTHER_BODY)
        self.assert_rejected(source, {})
        self.assert_rejected(source, {\n            "paystack-signature": f"t={stamp},v1={key_id}:" + "0" * 128,\n        })
        self.assert_rejected(source, {\n            "paystack-signature": f"t={stamp},t={stamp},v1={key_id}:{valid}",\n        })
        self.assert_rejected(source, {\n            "paystack-signature": f"t={NOW - 301},v1={key_id}:{valid}",\n        })
        # A whsec_ endpoint must never silently downgrade to legacy sk_ HMAC.
        self.assert_rejected(source, {
            "x-paystack-signature": digest(
                source.get_signing_secret(), BODY, hashlib.sha512
            )
        })

    def test_unknown_provider_never_falls_back_to_custom(self):
        self.assert_rejected(sender("unsupported"), {})
