"""Production-safe credential redaction regressions for Go history keys."""
import json

from apps.webhooks.log_redaction import REDACTED, safe_body, safe_headers, safe_text


def test_history_credential_is_redacted_in_diagnostics():
    credential = "whdr_" + "a1" * 32
    assert safe_text("history key: " + credential) == "history key: " + REDACTED
    assert safe_text("history key: " + credential.upper()) == "history key: " + REDACTED
    assert json.loads(safe_body({"message": credential})) == {"message": REDACTED}
    assert safe_headers({"X-Request-ID": credential}) == {"X-Request-ID": REDACTED}


def test_history_credential_redaction_preserves_normal_text():
    assert safe_text("history read completed") == "history read completed"
    assert safe_text("whdr_short") == "whdr_short"


def test_polling_credential_is_redacted_without_altering_normal_text():
    credential = "whpc_" + "c2" * 32
    assert safe_text("consumer " + credential) == "consumer " + REDACTED
    assert safe_headers({"X-Request-ID": credential}) == {"X-Request-ID": REDACTED}
    assert json.loads(safe_body({"description": credential})) == {"description": REDACTED}
    assert safe_text("whpc_short sample") == "whpc_short sample"
