"""Offline, synthetic-only SDK fixture generation and verification."""
import json
import sys
from unittest.mock import patch
from urllib.parse import urlencode

from apps.ingress.braintree_sandbox_sdk import (
    SandboxCredentials,
    sandbox_gateway,
    verify_sandbox_notification,
)

creds = SandboxCredentials("fixturemerchant", "fixturepublic", "fixtureprivate")
if sys.argv[1] == "generate":
    kind = sys.argv[2]
    if kind not in {"check", "subscription_went_past_due"}:
        raise SystemExit(1)
    with (
        patch("socket.socket.connect", side_effect=AssertionError("network forbidden")),
        patch("socket.create_connection", side_effect=AssertionError("network forbidden")),
    ):
        notice = sandbox_gateway(creds).webhook_testing.sample_notification(kind, "fixture-local")
    sys.stdout.buffer.write(urlencode(notice).encode("ascii"))
elif sys.argv[1] == "verify":
    with (
        patch("socket.socket.connect", side_effect=AssertionError("network forbidden")),
        patch("socket.create_connection", side_effect=AssertionError("network forbidden")),
    ):
        result = verify_sandbox_notification(sys.stdin.buffer.read(262144), creds)
    print(json.dumps({
        "kind": result.event_type,
        "occurred_at": result.event_time.isoformat(),
        "receipt_key": result.receipt_key,
    }))
elif sys.argv[1] == "serve":
    from apps.ingress.braintree_private_verifier import PrivateVerifierServer, Scope, Verifier

    path, token, *ids = sys.argv[2:]
    with (
        patch("socket.socket.connect", side_effect=AssertionError("network forbidden")),
        patch("socket.create_connection", side_effect=AssertionError("network forbidden")),
        PrivateVerifierServer(path, Verifier(Scope(*ids), token, creds)) as server,
    ):
        server.serve_forever()
else:
    raise SystemExit(1)
