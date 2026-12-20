"""Bounded Braintree SDK adapter for sandbox rehearsals; no public routes."""

import base64
import binascii
import hashlib
import re
from dataclasses import dataclass, field
from datetime import UTC, datetime
from urllib.parse import parse_qsl
from xml.parsers.expat import ExpatError

MAX_FORM_BYTES = 1024 * 1024
_EVENT_KIND = re.compile(r"[a-z][a-z0-9_]{0,159}")


class BraintreeSandboxRejected(ValueError):
    """Safe generic error; never includes a provider exception or callback data."""


@dataclass(frozen=True)
class SandboxCredentials:
    merchant_id: str = field(repr=False)
    public_key: str = field(repr=False)
    private_key: str = field(repr=False)


@dataclass(frozen=True)
class VerifiedSandboxNotification:
    event_type: str
    event_time: datetime
    receipt_key: str


def _reject():
    return BraintreeSandboxRejected("Braintree sandbox callback could not be verified.")


def sandbox_gateway(credentials: SandboxCredentials):
    """Build an isolated, fixed-sandbox SDK gateway with bounded credentials."""
    import braintree

    for value in (credentials.merchant_id, credentials.public_key, credentials.private_key):
        if not isinstance(value, str) or not value or len(value) > 255 or not value.isascii():
            raise _reject()
        if not re.fullmatch(r"[A-Za-z0-9_-]+", value):
            raise _reject()

    return braintree.BraintreeGateway(braintree.Configuration(
        braintree.Environment.Sandbox,
        merchant_id=credentials.merchant_id,
        public_key=credentials.public_key,
        private_key=credentials.private_key,
    ))


def verify_sandbox_notification(raw_body: bytes, credentials: SandboxCredentials):
    """Authenticate with Braintree's SDK and return only safe normalized metadata."""
    from braintree.exceptions.invalid_signature_error import InvalidSignatureError

    if not isinstance(raw_body, bytes) or not 0 < len(raw_body) <= MAX_FORM_BYTES:
        raise _reject()
    try:
        form = parse_qsl(
            raw_body.decode("ascii"), keep_blank_values=True, strict_parsing=True,
            encoding="ascii", errors="strict", max_num_fields=2,
        )
        values = dict(form)
        if len(form) != 2 or set(values) != {"bt_signature", "bt_payload"}:
            raise _reject()
        signature, payload = values["bt_signature"], values["bt_payload"]
        if not 0 < len(signature) <= 4096 or not payload:
            raise _reject()
        # Resource/encoding checks only. The SDK authenticates original form
        # values, never the compacted payload used for this validation.
        decoded = base64.b64decode(payload.replace("\n", ""), validate=True)
        xml = decoded.decode("utf-8")
        if not xml or "\x00" in xml or "<!DOCTYPE" in xml or "<!ENTITY" in xml:
            raise _reject()
        result = sandbox_gateway(credentials).webhook_notification.parse(signature, payload)
        if not isinstance(result.kind, str) or not _EVENT_KIND.fullmatch(result.kind):
            raise _reject()
        if not isinstance(result.timestamp, datetime):
            raise _reject()
        # The provider documents callback timestamps as UTC; old SDK objects
        # sometimes represent UTC as a naive datetime.
        timestamp = (
            result.timestamp.replace(tzinfo=UTC) if result.timestamp.tzinfo is None
            else result.timestamp.astimezone(UTC)
        )
    except (ValueError, TypeError, KeyError, AttributeError, binascii.Error, ExpatError,
            InvalidSignatureError):
        raise _reject() from None

    # For retry correlation, not for signature verification or global identity.
    # A future caller must scope this key to the exact project and source.
    return VerifiedSandboxNotification(
        result.kind, timestamp, hashlib.sha256(decoded).hexdigest(),
    )
