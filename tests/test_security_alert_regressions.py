"""Security regressions for input validation and SSE encoding."""

import json

import pytest

from apps.ingress.delivery_contracts import InvalidDeliveryContract, _segments
from apps.operator_dashboard.access import _valid_token
from apps.support.api import sse
from apps.webhooks.log_redaction import sensitive_key


@pytest.mark.parametrize("key", ["API_KEY", "APIKey", "apiKey", "ACCESS_TOKEN", "AccessToken"])
def test_case_normalization_preserves_redaction(key):
    assert sensitive_key(key)


def test_long_untrusted_key_and_token():
    assert sensitive_key("A" * 100_000 + "Token")
    assert not _valid_token("A" * 100_000)
    assert _valid_token("abc.DEF.ghi_")
    assert not _valid_token("abc..ghi")
    assert not _valid_token("abc.é.ghi")


def test_field_path_ascii_contract():
    assert _segments("payload.API_key2") == ["payload", "API_key2"]
    for value in ("payload.é", "payload.1a", "payload.__proto__", "payload.a-b"):
        with pytest.raises(InvalidDeliveryContract):
            _segments(value)


def test_sse_json_preserves_text_without_html_markup():
    value = "<script>alert(1)</script>&"
    frame = sse("delta", {"text": value})
    assert "<" not in frame and ">" not in frame and "&" not in frame
    assert json.loads(frame.splitlines()[1].removeprefix("data: ")) == {"text": value}
