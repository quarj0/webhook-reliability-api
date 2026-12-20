"""Private socket assurance; generated fixtures are not sandbox activation evidence."""
import io
import json
from types import SimpleNamespace
from urllib.parse import urlencode
from uuid import UUID

import pytest

from apps.ingress.braintree_private_verifier import (
    PrivateHandler,
    PrivateVerifierServer,
    Scope,
    Verifier,
    private_secret,
)
from apps.ingress.braintree_sandbox_sdk import SandboxCredentials, sandbox_gateway

_SCOPE = Scope(*(str(UUID(int=i)) for i in range(1, 5)))
_TOKEN = "1b" * 32
_CREDS = SandboxCredentials("sandboxmerchant", "sandboxpublic", "sandboxprivate")


class PrivateRequest:
    """Memory-only HTTP request transport, including raw HTTP header parsing."""

    def __init__(self, wire):
        self.wire = io.BytesIO(wire)
        self.output = bytearray()

    def settimeout(self, _seconds):
        pass

    def makefile(self, mode, _buffer_size):
        assert mode == "rb"
        return self.wire

    def sendall(self, data):
        self.output.extend(data)


@pytest.fixture
def send():
    braintree = pytest.importorskip("braintree")
    server = SimpleNamespace(verifier=Verifier(_SCOPE, _TOKEN, _CREDS))

    def request(operation, body, *, duplicate_headers=(), **overrides):
        headers = {
            "Authorization": "Bearer " + _TOKEN,
            "X-Hookstride-Workspace": _SCOPE.workspace,
            "X-Hookstride-Project": _SCOPE.project,
            "X-Hookstride-Source": _SCOPE.source,
            "X-Hookstride-Activation": _SCOPE.activation,
            "Content-Type": "application/x-www-form-urlencoded",
            "Content-Length": str(len(body)),
        }
        headers.update(overrides)
        wire = f"POST {operation} HTTP/1.0\r\n"
        wire += "".join(f"{key}: {value}\r\n" for key, value in (
            *headers.items(), *duplicate_headers,
        ))
        transport = PrivateRequest(wire.encode() + b"\r\n" + body)
        PrivateHandler(transport, "", server)
        leader, raw = bytes(transport.output).split(b"\r\n\r\n", 1)
        status = int(leader.split(b" ", 2)[1])
        return status, json.loads(raw) if raw else None

    return request, braintree


def test_private_verification_is_scoped_and_returns_only_normalized_metadata(send):
    request, braintree = send
    fields = sandbox_gateway(_CREDS).webhook_testing.sample_notification(
        braintree.WebhookNotification.Kind.SubscriptionWentPastDue, "fixture-subscription"
    )
    body = urlencode(fields).encode()
    status, result = request("/verify", body)
    assert status == 200
    assert set(result) == {"kind", "occurred_at", "receipt_key"}
    assert result["kind"] == "subscription_went_past_due"
    reordered = urlencode(list(reversed(list(fields.items())))).encode()
    assert request("/verify", reordered) == (200, result)
    for field in ("Workspace", "Project", "Source", "Activation"):
        wrong_scope = {"X-Hookstride-" + field: _SCOPE.source + "x"}
        assert request("/verify", body, **wrong_scope) == (404, None)
    assert request("/verify", body, Authorization="Bearer " + "dd" * 32) == (404, None)
    assert request("/verify", body, duplicate_headers=((
        "X-Hookstride-Source", _SCOPE.source,
    ),)) == (404, None)
    assert request("/verify", body, **{"Transfer-Encoding": "chunked"}) == (400, None)
    assert request("/verify", body, **{"Content-Type": "application/json"}) == (415, None)
    assert request("/verify", body, **{"Content-Length": str(len(body) + 1)}) == (400, None)
    fields["bt_signature"] = fields["bt_signature"].replace(_CREDS.public_key, "wrong")
    assert request("/verify", urlencode(fields).encode()) == (401, None)


def test_private_challenge_is_sdk_backed_and_never_exposes_raw_credentials(send):
    request, _ = send
    challenge = "a0" * 12
    path = "/challenge"
    expected = sandbox_gateway(_CREDS).webhook_notification.verify(challenge)
    assert request(path, ("bt_challenge=" + challenge).encode()) == (
        200, {"challenge_response": expected},
    )
    assert request(path, b"bt_challenge=malformed") == (401, None)
    assert request(path, b"bt_challenge=" + b"0" * 128) == (413, None)
    assert request(path, b"bt_challenge=malformed", Authorization="bad") == (404, None)


def test_refuses_socket_in_world_accessible_directory(tmp_path):
    parent = tmp_path / "shared"
    parent.mkdir(mode=0o777)
    parent.chmod(0o777)
    with pytest.raises(ValueError, match="private"):
        PrivateVerifierServer(str(parent / "sock"), Verifier(_SCOPE, _TOKEN, _CREDS))



def test_file_secrets_are_bounded_and_not_ambiguous(tmp_path):
    path = tmp_path / "fixture-secret"
    path.write_bytes(b"fixture-private-key\n")
    env = {"SDK_PRIVATE_KEY_FILE": str(path)}
    assert private_secret(env, "SDK_PRIVATE_KEY") == "fixture-private-key"
    with pytest.raises(ValueError, match="exactly one"):
        private_secret({**env, "SDK_PRIVATE_KEY": "also-inline"}, "SDK_PRIVATE_KEY")
    path.write_bytes(b"x" * 257)
    with pytest.raises(ValueError, match="could not be loaded"):
        private_secret(env, "SDK_PRIVATE_KEY")
