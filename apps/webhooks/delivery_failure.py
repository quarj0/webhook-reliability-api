"""Classify delivery failures without logging receiver or infrastructure secrets."""

from contextlib import nullcontext

from gevent import Timeout, monkey

SIGNING_KEY_UNAVAILABLE = "Destination signing key unavailable."
PROXY_TCP_UNAVAILABLE = "Hookstride delivery proxy connection failed."
PROXY_UNAVAILABLE = "Delivery proxy did not establish a connection."
HTTP_POOL_UNAVAILABLE = "Hookstride HTTP connection pool unavailable."
DESTINATION_POLICY_DENIED = "Destination blocked by delivery network policy."


class DeliveryDeadlineExceeded(Exception):
    pass


def delivery_deadline(seconds):
    # Production uses gevent. HTTPX's own timeouts are per I/O operation.
    if monkey.is_module_patched("socket"):
        return Timeout(seconds, DeliveryDeadlineExceeded())
    return nullcontext()


def classify_failure(*, code, error, acknowledged=False):
    """Classify stored evidence, leaving historical transport ambiguity visible."""
    if acknowledged:
        return "receiver_acknowledged"
    if code is not None and 300 <= code <= 599:
        return "http_response"
    if error in {SIGNING_KEY_UNAVAILABLE, HTTP_POOL_UNAVAILABLE, PROXY_TCP_UNAVAILABLE}:
        return "hookstride_infrastructure"
    if error in {
        "Account is disabled.",
        "Project is disabled.",
        "Endpoint is disabled.",
        "Event type cannot be sent as an HTTP header.",
        "Destination delivery contract is invalid.",
        "Destination URL validation failed.",
        DESTINATION_POLICY_DENIED,
    }:
        return "destination_configuration_or_policy"
    if error == PROXY_UNAVAILABLE or error.startswith("ProxyError"):
        return "proxy_path_unconfirmed"
    return "transport_or_unknown"
