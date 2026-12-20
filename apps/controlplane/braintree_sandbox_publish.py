"""Publish exactly one operator-provisioned Braintree dev fixture, not a public source."""

import json
import os
from dataclasses import dataclass
from uuid import UUID

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from apps.ingress.models import IncomingSource


@dataclass(frozen=True)
class BraintreeSandboxBinding:
    target: UUID
    workspace: UUID
    project: UUID
    source: UUID
    activation: UUID
    destination: UUID


def sandbox_binding(environ):
    """The opt-in is supplied to the isolated staging publisher only."""
    if environ.get("HOOKSTRIDE_BRAINTREE_SYNC_MODE") != "sandbox-only":
        return None
    ids = []
    for name in ("TARGET", "WORKSPACE", "PROJECT", "SOURCE", "ACTIVATION", "DESTINATION"):
        value = environ.get(f"HOOKSTRIDE_BRAINTREE_{name}_ID", "")
        try:
            parsed = UUID(value)
        except (ValueError, TypeError, AttributeError):
            return None
        if parsed.int == 0 or str(parsed) != value:
            return None
        ids.append(parsed)
    if len(set(ids)) != len(ids):
        return None
    return BraintreeSandboxBinding(*ids)


def seal_braintree_sandbox(binding, key):
    # No merchant ID, key, source signing secret, callback token, or payload
    # is projected to Go. The SDK worker owns the sandbox credentials.
    payload = json.dumps({
        "id": str(binding.source),
        "project": str(binding.project),
        "provider": "braintree",
        "braintree_workspace": str(binding.workspace),
        "braintree_activation": str(binding.activation),
        "routes": [{"event_pattern": "*", "destination": str(binding.destination)}],
    }).encode()
    nonce = os.urandom(12)
    aad = f"hookstride:go-inbound:v1:{binding.project}:{binding.source}".encode("ascii")
    return binding.source, nonce + AESGCM(key).encrypt(nonce, payload, aad)


def published_sandbox_inbound(
    cursor, *, config, workspace_id, project_id, inbound_key, initial, environ=None,
):
    """Add the sandbox snapshot only to an existing, exact fleet refresh."""
    ordinary = config.inbound
    if initial or not inbound_key:
        return ordinary
    binding = sandbox_binding(os.environ if environ is None else environ)
    if (
        binding is None or binding.workspace != workspace_id or binding.project != project_id
        or binding.destination not in {pk for pk, _ in config.destinations}
        or binding.source in {pk for pk, _ in ordinary}
    ):
        return ordinary
    if IncomingSource.objects.filter(pk=binding.source).exists():
        return ordinary
    # Query and lock the same target-specific map and committed activation that
    # the Go receiver will recheck. A stale binding does not interfere with
    # ordinary project sync, whose pruning step removes any old private entry.
    cursor.execute(
        """SELECT true FROM hookstride_data.managed_inbound_authority a
           JOIN hookstride_data.projects p ON p.id = a.project_id
           JOIN hookstride_data.workspace_intake_projects w ON w.project_id = p.id
           WHERE p.id=%s AND w.workspace_id=%s AND a.activation_id=%s
             AND p.active AND p.environment='production'
             AND p.config_expires_at > statement_timestamp()
             AND a.prepared_allocation_id IS NULL AND a.expires_at > statement_timestamp()
             AND (SELECT t.id FROM hookstride_data.workspace_escrow_authority t
                  WHERE t.singleton) = %s
             AND EXISTS (
                 SELECT 1 FROM hookstride_data.destinations d
                 WHERE d.project_id=p.id AND d.id=%s AND d.active
             )
           FOR SHARE OF p, a, w""",
        (
            binding.project, binding.workspace, binding.activation,
            binding.target, binding.destination,
        ),
    )
    if cursor.fetchone() != (True,):
        return ordinary
    return (*ordinary, seal_braintree_sandbox(binding, inbound_key))
