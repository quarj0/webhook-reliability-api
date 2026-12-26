"""Regression coverage for literal ASCII token/path parsing and redaction."""

import pytest

from apps.ingress.delivery_contracts import (
    FieldMapError,
    InvalidDeliveryContract,
    InvalidFieldMap,
    field_map_error_message,
    validate_field_map,
)
from apps.operator_dashboard import access
from apps.webhooks.log_redaction import REDACTED, safe_value, sensitive_key


@pytest.mark.parametrize("value", ["a.b.c", "AZ_-09.a.z", "a" * 8188 + ".b.c"])
def test_literal_jwt_grammar_accepts_only_expected_ascii_shape(value):
    assert access._valid_assertion(value)


@pytest.mark.parametrize("value", [
    "", "a..b", "a.b.c.d", "a.b.c=", "a.b.c\n", "a.b.ß", "a.b/c",
    "a" * 8192, "a" * 8189 + ".b.c",
])
def test_malformed_assertion_is_rejected_before_key_fetch(value, settings, monkeypatch):
    settings.HOOKSTRIDE_OPS_ACCESS_ISSUER = "https://fixture.cloudflareaccess.com"
    settings.HOOKSTRIDE_OPS_ACCESS_AUD = "a" * 64
    settings.HOOKSTRIDE_OPS_OPERATOR_EMAILS = {"fixture@example.test"}

    def no_fetch(*_):
        pytest.fail("Malformed assertion must not trigger a key lookup")

    monkeypatch.setattr(access, "access_keys", no_fetch)
    assert access.operator_email(value) is None


@pytest.mark.parametrize("path", ["a..b", "a.1b", "a.ß", "a.b-", "a.__proto__", "a\n", "a" * 161])
def test_field_map_rejects_invalid_paths(path):
    with pytest.raises(InvalidDeliveryContract):
        validate_field_map({path: "event.id"})


def test_field_map_preserves_safe_identifier_grammar_and_finite_numbers():
    mapping = {"A0._key": "payload.a1._value", "_": {"const": -10.25}}
    assert validate_field_map(mapping) == mapping
    for number in (float("inf"), float("-inf"), float("nan")):
        with pytest.raises(InvalidDeliveryContract):
            validate_field_map({"count": {"const": number}})


@pytest.mark.parametrize("key", [
    "apiKey", "APIKey", "API-KEY", "ACCESS_TOKEN", "accessToken", "clientSecret",
    "a123Password", "x-APIKey", "A" * 260_000 + "Token",
])
def test_camel_case_redaction_is_safe_even_with_payload_sized_key(key):
    assert sensitive_key(key)
    assert safe_value({key: "private fixture"}) == {key[:100]: REDACTED}


def test_long_acronym_is_non_sensitive_and_does_not_backtrack():
    key = "A" * 260_000
    assert not sensitive_key(key)
    assert safe_value({key: "public fixture"}) == {key[:100]: "public fixture"}

@pytest.mark.parametrize("reason", list(FieldMapError))
def test_safe_field_map_vocabulary_preserves_known_validation_details(reason):
    assert field_map_error_message(InvalidFieldMap(reason)) == reason.value


def test_unknown_field_map_exception_never_returns_internal_text():
    assert field_map_error_message(InvalidDeliveryContract("INTERNAL fixture detail")) == (
        FieldMapError.JSON.value
    )
