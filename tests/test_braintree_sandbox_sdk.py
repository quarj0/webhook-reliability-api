import dataclasses
from urllib.parse import urlencode

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError

from apps.ingress.braintree_sandbox_sdk import (
    MAX_FORM_BYTES,
    BraintreeSandboxRejected,
    SandboxCredentials,
    verify_sandbox_notification,
)


def test_sandbox_command_is_disabled_by_default(monkeypatch):
    monkeypatch.delenv("HOOKSTRIDE_BRAINTREE_SANDBOX_VERIFY", raising=False)
    with pytest.raises(CommandError, match="not enabled"):
        call_command("verify_braintree_sandbox_callback")


@pytest.fixture
def sdk_fixture():
    braintree = pytest.importorskip("braintree")
    creds = SandboxCredentials("fixture-merchant", "fixture-public", "fixture-private")
    config = braintree.Configuration(
        braintree.Environment.Sandbox,
        merchant_id=creds.merchant_id, public_key=creds.public_key, private_key=creds.private_key,
    )
    gateway = braintree.BraintreeGateway(config)
    sample = gateway.webhook_testing.sample_notification(
        braintree.WebhookNotification.Kind.SubscriptionWentPastDue, "fixture-subscription",
    )
    return creds, sample


def test_sdk_authenticates_and_stably_correlates_sandbox_fixtures(sdk_fixture):
    creds, sample = sdk_fixture
    first = verify_sandbox_notification(urlencode(sample).encode(), creds)
    reordered = urlencode(list(reversed(list(sample.items())))).encode()
    again = verify_sandbox_notification(reordered, creds)
    assert first == again
    assert first.event_type == "subscription_went_past_due"
    assert first.event_time.utcoffset().total_seconds() == 0
    assert len(first.receipt_key) == 64
    assert "fixture-private" not in repr(creds)
    assert "fixture-subscription" not in repr(first)


def test_sdk_rejects_misaligned_sandbox_credentials(sdk_fixture):
    creds, sample = sdk_fixture
    body = urlencode(sample).encode()
    for changed in (
        dataclasses.replace(creds, public_key="different-public"),
        dataclasses.replace(creds, private_key="different-private"),
    ):
        with pytest.raises(BraintreeSandboxRejected, match="could not be verified") as failure:
            verify_sandbox_notification(body, changed)
        assert "fixture-private" not in str(failure.value)


def test_sandbox_verifier_rejects_invalid_form_before_returning_metadata(sdk_fixture):
    creds, sample = sdk_fixture
    valid_form = urlencode(sample).encode()
    for body in (
        b"x" * (MAX_FORM_BYTES + 1),
        valid_form + b"&bt_payload=extra",
        b"bt_signature=invalid&bt_payload=not-valid-base64",
        b"bt_signature=%AB&bt_payload=WA%3D%3D",
    ):
        with pytest.raises(BraintreeSandboxRejected):
            verify_sandbox_notification(body, creds)
