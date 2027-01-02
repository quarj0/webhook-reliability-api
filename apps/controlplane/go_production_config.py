"""Create trusted encrypted configuration witnesses for a restricted Go publisher."""

import json
from datetime import UTC
from uuid import UUID

from django.conf import settings
from django.db import connection, transaction
from django.utils import timezone

from apps.billing.go_escrow import (
    GoEscrowConflict,
    _read_allocation,
    _target_identity,
    allocation_plan_current,
)
from apps.controlplane.go_dashboard_replay_key import replay_credential
from apps.controlplane.go_fleet_commission import (
    _active_scope,
    _configuration,
    _require_frozen_django_scope,
)
from apps.controlplane.go_history_key import fleet_history_token, history_key_digest
from apps.controlplane.go_inbound_sync import inbound_commit_proof_digest

MAX_CONFIGURATION_BYTES = 4 * 1024 * 1024


def _encrypted_hex(blob):
    # AES-GCM nonce and authentication tag alone account for 28 bytes.
    if not isinstance(blob, bytes) or len(blob) < 28:
        raise GoEscrowConflict("Expected an authenticated encrypted configuration blob.")
    return blob.hex()


def _digest_hex(digest):
    if not isinstance(digest, bytes) or len(digest) != 32:
        raise GoEscrowConflict("Expected a 32-byte configuration digest.")
    return digest.hex()


def _project_payload(project_id, config, retention, *, inbound_key=None):
    """Serialize only the already encrypted, scope-bound configuration."""
    if config.disabled_reason:
        raise GoEscrowConflict(config.disabled_reason)
    if getattr(config, "environment", "production") != "production" or any(
        scopes is not None for scopes in getattr(config, "key_scopes", {}).values()
    ):
        raise GoEscrowConflict("This publisher contract requires production and legacy key scope.")
    if type(retention) is not int or not 1 <= retention <= 365:
        raise GoEscrowConflict("Invalid configured event retention period.")
    names = dict(config.destinations)
    delivery = dict(config.delivery)
    inbound = dict(config.inbound)
    if (
        len(names) != len(config.destinations) or len(delivery) != len(config.delivery)
        or set(names) != set(delivery) or len(inbound) != len(config.inbound)
        or not set(config.delivery_replay_policies).issubset(delivery)
        or len({digest for digest, _ in config.keys}) != len(config.keys)
    ):
        raise GoEscrowConflict("The project configuration has incomplete or duplicate scope.")
    history = None
    if settings.GO_DASHBOARD_READ_TOKEN:
        token = fleet_history_token(settings.GO_DASHBOARD_READ_TOKEN, project_id)
        history = _digest_hex(history_key_digest(token, project_id))
    return {
        "project_id": str(project_id),
        "retention_days": retention,
        "history_digest": history,
        "keys": [
            {"digest": _digest_hex(digest), "expires_at": expiry.isoformat() if expiry else None}
            for digest, expiry in config.keys
        ],
        "destinations": [
            {
                "id": str(destination_id), "name": names[destination_id],
                "config": _encrypted_hex(delivery[destination_id]),
                "replay_policy": (
                    _digest_hex(config.delivery_replay_policies[destination_id])
                    if destination_id in config.delivery_replay_policies else None
                ),
            }
            for destination_id in sorted(names)
        ],
        "inbound": [
            {
                "id": str(source_id), "config": _encrypted_hex(blob),
                **({"commit_proof_digest": _digest_hex(inbound_commit_proof_digest(
                    project_id, source_id, blob, inbound_key,
                ))} if inbound_key is not None else {}),
            }
            for source_id, blob in sorted(inbound.items())
        ],
    }


def stage_commissioned_configuration(
    *, workspace_id, allocation_id, expected_target_id, handoff_epoch, delivery_key, inbound_key,
):
    """Generate and stage a whole-workspace witness in one source snapshot.

    This is a source transaction, not a Go publication transaction. Never
    hold Go advisory locks or invoke a target connection while it is open.
    The durable stage cannot activate intake or renew configuration leases.
    """
    workspace_id, allocation_id = UUID(str(workspace_id)), UUID(str(allocation_id))
    expected_target_id, handoff_epoch = UUID(str(expected_target_id)), UUID(str(handoff_epoch))
    if (
        connection.vendor != "postgresql" or not all(
            value.int for value in (workspace_id, allocation_id, expected_target_id, handoff_epoch)
        ) or len(delivery_key) != 32 or len(inbound_key) != 32
    ):
        raise GoEscrowConflict("Expected a pinned PostgreSQL source and both encryption keys.")
    with transaction.atomic(durable=True), connection.cursor() as cursor:
        # Establish the isolation before the first source query. All source
        # reads, payload generation and the SQL-side fingerprint share it.
        cursor.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
        cursor.execute("SET LOCAL lock_timeout = '3s'")
        cursor.execute("SET LOCAL statement_timeout = '15s'")
        scope = _active_scope(workspace_id)
        if not 0 < len(scope) <= 200:
            raise GoEscrowConflict("Expected between 1 and 200 active projects.")
        _require_frozen_django_scope(workspace_id, scope, handoff_epoch)
        allocation = _read_allocation(workspace_id, allocation_id)
        now = timezone.now().astimezone(UTC)
        if (
            allocation.workspace_id != workspace_id or allocation.target_id != expected_target_id
            or allocation.consumed is not None or allocation.refund_seal_requested_at is not None
            or allocation.month != now.date().replace(day=1) or allocation.expires_at <= now
            or sorted(allocation.project_ids) != sorted(str(project) for project in scope)
            or not allocation_plan_current(allocation, now)
        ):
            raise GoEscrowConflict("The workspace reservation is no longer current.")
        retention = {
            "free": settings.WEBHOOK_FREE_LOG_RETENTION_DAYS,
            "flex": settings.WEBHOOK_EVENT_RETENTION_DAYS,
            "team": settings.WEBHOOK_TEAM_LOG_RETENTION_DAYS,
        }[allocation.source]
        payload = {"version": 1, "projects": [
            _project_payload(
                project, _configuration(project, delivery_key, inbound_key, initial=False),
                retention, inbound_key=inbound_key,
            ) for project in scope
        ]}
        # Only send this optional field once the restricted replay contract
        # is installed. Older publishers reject unknown configuration keys.
        cursor.execute(
            "SELECT to_regprocedure('hookstride_data.api_dashboard_replay("
            "bytea,uuid,uuid,uuid,boolean,uuid,uuid)') IS NOT NULL"
        )
        if cursor.fetchone()[0]:
            for row in payload["projects"]:
                try:
                    _, digest = replay_credential(row["project_id"], workspace_id, handoff_epoch)
                except ValueError:
                    # Leave the grant absent without interrupting normal delivery.
                    continue
                row["dashboard_replay_digest"] = _digest_hex(digest)
        encoded = json.dumps(payload, separators=(",", ":"))
        if len(encoded.encode("utf-8")) > MAX_CONFIGURATION_BYTES:
            raise GoEscrowConflict("The encrypted workspace configuration exceeds the stage limit.")
        cursor.execute(
            """SELECT hookstride_data.stage_commissioned_workspace_config(
                   %s, %s, %s, %s, %s::jsonb)""",
            (workspace_id, allocation_id, expected_target_id, handoff_epoch, encoded),
        )
        row = cursor.fetchone()
        if row is None or not isinstance(row[0], UUID) or not row[0].int:
            raise GoEscrowConflict("The trusted source stage returned no identity.")
        if cursor.fetchone() is not None:
            raise GoEscrowConflict("The trusted source stage returned multiple identities.")
        return row[0]


def publish_staged_configuration(
    target, *, workspace_id, allocation_id, expected_target_id, handoff_epoch, stage_id,
):
    """Consume a witness with the restricted publisher, in its own committed transaction.

    The source staging transaction must already be committed. The database
    authenticates the publisher session and rechecks all tenant/resource
    scope. A retry after an ambiguous commit must stage a fresh snapshot.
    """
    workspace_id, allocation_id, expected_target_id, handoff_epoch, stage_id = (
        UUID(str(value)) for value in (
            workspace_id, allocation_id, expected_target_id, handoff_epoch, stage_id,
        )
    )
    if connection.in_atomic_block or not all(
        value.int for value in (
            workspace_id, allocation_id, expected_target_id, handoff_epoch, stage_id,
        )
    ):
        raise GoEscrowConflict("Expected a committed source stage and nonzero identities.")
    if _target_identity(target) != expected_target_id:
        raise GoEscrowConflict("Go target identity does not match the configuration stage.")
    with target.transaction(), target.cursor() as cursor:
        cursor.execute("SET TRANSACTION ISOLATION LEVEL READ COMMITTED")
        cursor.execute("SET LOCAL statement_timeout = '15s'")
        cursor.execute(
            """SELECT hookstride_data.publish_commissioned_workspace_config(
                   %s, %s, %s, %s, %s)""",
            (workspace_id, allocation_id, expected_target_id, handoff_epoch, stage_id),
        )
        if cursor.fetchone() is None or cursor.fetchone() is not None:
            raise GoEscrowConflict("Expected a single configuration publication result.")
