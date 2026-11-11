"""Explicit, test-only encryption key; never a runtime/deployment fallback."""

import base64
import json

import pytest
from django.test import override_settings


@pytest.fixture(scope="session", autouse=True)
def destination_test_keyring():
    with override_settings(
        WEBHOOK_SIGNING_KEYS=json.dumps(
            {"k1": base64.urlsafe_b64encode(b"test-only-outbound-key-material!").decode()}
        ),
        WEBHOOK_SIGNING_ACTIVE_KEY_ID="k1",
        WEBHOOK_SIGNING_WRITE_MODE="encrypted",
        WEBHOOK_SIGNING_ALLOW_PLAINTEXT=False,
    ):
        yield
