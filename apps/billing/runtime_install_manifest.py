"""Canonical review-only runtime installation contract (never applies it)."""

import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SQL_ORDER = (
    "paid_pending_publisher_draft.sql",
    "delivery_claim_authority_draft.sql",
    "delivery_retention_authority.sql",
    "event_plan_meter.sql",
    "event_plan_financial_reconciliation.sql",
    "custom_period_foundation.sql",
    "custom_scope_roster.sql",
    "versioned_outbound_acceptance_witness.sql",
    "polling_control_authority.sql",
    "polling_runtime_authority.sql",
    "polling_role_readiness.sql",
    "polling_lease_schema.sql",
    "polling_leases.sql",
    "polling_projection.sql",
    "event_plan_polling.sql",
    "event_plan_holds.sql",
    "custom_period_meter.sql",
    "event_plan_outbound_acceptance.sql",
    "event_plan_funded_retention.sql",
    "event_plan_inbound_acceptance.sql",
    "custom_inbound_meter.sql",
    "event_plan_inbound_holds.sql",
    "custom_held_meter.sql",
    "custom_financial_reconciliation.sql",
    "event_plan_scope_publisher.sql",
    "custom_scope_publisher.sql",
    "custom_delivery_authority.sql",
    "common_versioned_delivery_prune.sql",
    "custom_billing_router_witness.sql",
    "versioned_billing_router.sql",
    "versioned_billing_role_heartbeat.sql",
    "versioned_billing_connection_identity.sql",
    "versioned_delivery_project_commission.sql",
    "experimental/scheduled_replay_reservation.sql",
    "experimental/scheduled_replay_publication.sql",
    "experimental/scheduled_replay_due.sql",
    "experimental/lease_replay_recovery.sql",
    "experimental/lease_replay_publication.sql",
    "versioned_auto_replay_authority.sql",
    "versioned_polling_publication.sql",
    "versioned_polling_group_scope.sql",
    "versioned_inbound_scope_publisher.sql",
    "versioned_reference_owner.sql",
    "versioned_hold_expiry_notice.sql",
    "inbound_mtls_bound.sql",
    "inbound_mtls_publish.sql",
    "delivery_mtls_authority.sql",
    "versioned_mtls_delivery_publication.sql",
    "versioned_mtls_funded_continuity.sql",
    "versioned_mtls_client_ingress.sql",
    "versioned_mtls_client_readiness.sql",
    "versioned_hold_worker_runtime.sql",
    "versioned_billing_operational_readiness.sql",
    "versioned_saml_commercial_authority.sql",
    "versioned_billing_operational_status.sql",
    "versioned_paid_activation_configuration.sql",
    "versioned_paid_configuration_witness.sql",
    "versioned_paid_inbound_projection.sql",
    "versioned_paid_polling_projection.sql",
    "versioned_paid_mtls_projection.sql",
    "versioned_paid_replay_projection.sql",
    "versioned_private_control_source.sql",
    "versioned_private_control_proof.sql",
    "versioned_private_control_wire_readiness.sql",
    "versioned_bearer_receipt_proof.sql",
)
EXPLICIT_TRANSACTIONS = frozenset(
    path for path in SQL_ORDER if path.startswith("experimental/")
)


def schema_entries():
    entries = []
    for path in SQL_ORDER:
        content = (ROOT / "dataplane" / path).read_bytes()
        entries.append({"path": path, "sha256": hashlib.sha256(content).hexdigest()})
    return entries


def dormant_schema_digest():
    canonical = json.dumps(
        {"format": "review-versioned-billing-schema-v1", "entries": schema_entries()},
        sort_keys=True, separators=(",", ":"), allow_nan=False,
    ).encode()
    return hashlib.sha256(canonical).hexdigest()


def atomic_sql(path):
    if path not in SQL_ORDER:
        raise RuntimeError("SQL is not in the reviewed installation order.")
    source = (ROOT / "dataplane" / path).read_text(encoding="utf-8")
    boundaries = [
        line.strip() for line in source.splitlines()
        if line.strip() in {"BEGIN;", "COMMIT;"}
    ]
    expected = ["BEGIN;", "COMMIT;"] if path in EXPLICIT_TRANSACTIONS else []
    if boundaries != expected:
        raise RuntimeError("Unexpected transaction boundary in reviewed SQL.")
    if expected:
        source = "\n".join(
            line for line in source.splitlines() if line.strip() not in {"BEGIN;", "COMMIT;"}
        )
    return source


ROLE_SIGNATURES = {
    "base": (),
    "router": (
        "versioned_billing_router_heartbeat(uuid,text)",
        "versioned_billing_route_key(bytea)",
        "versioned_billing_route_project(uuid)",
        "versioned_billing_route_source(uuid,uuid)",
    ),
    "outbound": (
        "versioned_billing_role_heartbeat(text,uuid,text)",
        "event_plan_accept_outbound(bytea,text,text,text,jsonb,uuid,boolean)",
    ),
    "inbound": (
        "versioned_billing_role_heartbeat(text,uuid,text)",
        "event_plan_inbound_snapshot(uuid,uuid)",
        "event_plan_accept_inbound(uuid,uuid,uuid,bytea,text,text,text,text[])",
    ),
    "event_scope": (
        "versioned_billing_role_heartbeat(text,uuid,text)",
        "refresh_event_plan_lot_scope(uuid,uuid,uuid)",
    ),
    "custom_scope": (
        "versioned_billing_role_heartbeat(text,uuid,text)",
        "refresh_custom_period_scope(uuid,uuid,uuid)",
    ),
    "replay_worker": (
        "refresh_versioned_replay_worker()",
        "reserve_scheduled_replay(uuid,uuid)",
        "advance_lease_replay(uuid,uuid,integer)",
        "due_scheduled_replay_destinations(uuid,integer)",
        "staging_replay_dispatch_allowed(uuid,uuid)",
        "custom_dispatch_authorize(uuid,uuid,uuid,uuid)",
        "prune_commissioned_history(uuid)",
    ),
    "replay_publisher": (
        "publish_scheduled_replay(uuid,bigint,jsonb)",
        "publish_recovery_replay(uuid,bigint,jsonb)",
    ),
    "polling_runtime": (
        "polling_lease_runtime_ready(uuid)",
        "poll_runtime_lease_batch(bytea,uuid,uuid,uuid,integer,integer)",
        "poll_runtime_lease_ack(bytea,uuid,uuid,uuid,uuid,bigint)",
    ),
    "polling_publisher": ("publish_versioned_polling_projection(uuid,text,uuid,bigint)",),
    "polling_control": (
        "polling_control_ready(uuid)",
        "polling_project_capability(uuid,uuid,uuid,uuid)",
        "polling_control_inventory(uuid,uuid)",
        "polling_control_create_group(uuid,uuid,text,integer)",
        "polling_control_delete_group(uuid,uuid,uuid,text)",
        "polling_control_list_credentials(uuid,uuid,uuid,uuid,integer)",
        "polling_control_issue(uuid,uuid,uuid,bytea,text,boolean,boolean,timestamptz)",
        "polling_control_rotate(uuid,uuid,uuid,uuid,bytea,text,timestamptz)",
        "polling_control_revoke(uuid,uuid,uuid,uuid)",
    ),
    "inbound_scope": ("publish_versioned_inbound_source(uuid,text,uuid,uuid)",),
    "mtls_publisher": ("publish_versioned_mtls_delivery(uuid,text,uuid,bigint)",),
    "mtls_inbound_publisher": (
        "versioned_mtls_inbound_role_state(text)",
        "publish_versioned_mtls_inbound(uuid,text,uuid,bigint)",
    ),
    "mtls_listener": (
        "versioned_mtls_inbound_role_state(text)",
        "lookup_versioned_mtls_binding(bytea,bytea)",
        "check_versioned_mtls_client_readiness(uuid,uuid,uuid,text,uuid,bigint,text)",
        "observe_versioned_mtls_client_binding(bytea,bytea,bytea,uuid,uuid,uuid)",
    ),
    "mtls_writer": (
        "versioned_mtls_inbound_role_state(text)",
        "versioned_mtls_accept_outbound(bytea,bytea,bytea,bytea,uuid,uuid,text,uuid,"
        "text,text,text,jsonb,boolean)",
        "versioned_mtls_request_token(bytea,bytea,bytea,bytea,uuid,uuid,text,uuid)",
    ),
    "hold_worker": (
        "process_event_plan_hold(uuid,uuid,boolean)",
        "event_plan_hold_heartbeat(uuid,text)",
        "event_plan_due_holds(uuid,text,integer,boolean)",
        "event_plan_defer_hold(uuid,uuid)",
    ),
    "private_control_listener": (
        "versioned_private_control_role_state(text)",
        "versioned_private_control_read_verifier()",
        "versioned_private_control_capability(jsonb,text)",
        "versioned_private_control_observe(jsonb,bytea,text,uuid)",
        "versioned_private_control_wire_observe(uuid,uuid,text,text,bigint,bigint)",
    ),
    "private_control_writer": (
        "versioned_private_control_role_state(text)",
        "versioned_private_control_accept(bytea,text,jsonb,uuid)",
        "versioned_private_control_wire_record(bytea)",
    ),
}

# Wiring is a description of required separate audiences, not a grant script.
ROLE_WIRING = {
    "base": "ordinary-api:HOOKSTRIDE_DATA_PLANE_DATABASE_URL",
    "router": "ordinary-api:HOOKSTRIDE_BILLING_ROUTER_DATABASE_URL",
    "outbound": "ordinary-api:HOOKSTRIDE_BILLING_OUTBOUND_DATABASE_URL",
    "inbound": "ordinary-api:HOOKSTRIDE_BILLING_INBOUND_DATABASE_URL",
    "private_control_listener": "ordinary-api:HOOKSTRIDE_BILLING_PRIVATE_LISTENER_DATABASE_URL",
    "private_control_writer": "ordinary-api:HOOKSTRIDE_BILLING_PRIVATE_WRITER_DATABASE_URL",
    "hold_worker": "ordinary-api:HOOKSTRIDE_BILLING_HOLD_WORKER_DATABASE_URL",
    "event_scope": "source-sync:HOOKSTRIDE_EVENT_PLAN_SCOPE_PUBLISHER_DSN",
    "custom_scope": "source-sync:HOOKSTRIDE_CUSTOM_SCOPE_PUBLISHER_DSN",
    "replay_worker": "delivery-worker:HOOKSTRIDE_DATA_PLANE_DATABASE_URL",
    "replay_publisher": "source-sync:HOOKSTRIDE_VERSIONED_REPLAY_PUBLISHER_DSN",
    "polling_runtime": "ordinary-api:/run/polling/runtime.url",
    "polling_publisher": "source-sync:HOOKSTRIDE_VERSIONED_POLLING_PUBLISHER_DSN",
    "polling_control": "django-control:GO_POLLING_CONTROL_DATABASE_URL or /run/polling/control.url",
    "inbound_scope": "source-sync:HOOKSTRIDE_VERSIONED_INBOUND_SCOPE_DSN",
    "mtls_publisher": "source-sync:HOOKSTRIDE_VERSIONED_MTLS_PUBLISHER_DSN",
    "mtls_inbound_publisher": "source-sync:HOOKSTRIDE_VERSIONED_INBOUND_MTLS_PUBLISHER_DSN",
    "mtls_listener": "client-mtls:HOOKSTRIDE_GO_MTLS_AUTH_DATABASE_URL",
    "mtls_writer": "client-mtls:HOOKSTRIDE_DATA_PLANE_DATABASE_URL",
}


def review_install_contract():
    if set(ROLE_SIGNATURES) != set(ROLE_WIRING) or len(SQL_ORDER) != len(set(SQL_ORDER)):
        raise RuntimeError("Versioned billing review contract differs.")
    # Check the same exact boundaries the atomic PostgreSQL fixture uses.
    for path in SQL_ORDER:
        atomic_sql(path)
    return {
        "format": "review-versioned-billing-install-contract-v1",
        "review_only": True,
        "database_topology": "one physical PostgreSQL database, exact target and source owner",
        "runtime_manifest_digest": dormant_schema_digest(),
        "ordered_sql": schema_entries(),
        "roles": [
            {
                "kind": kind,
                "connection_scope": ROLE_WIRING[kind],
                "versioned_execute_interfaces": [
                    *signatures, "versioned_billing_connection_identity()",
                ],
                "existing_legacy_contract_required": kind in {"base", "replay_worker"},
            }
            for kind, signatures in ROLE_SIGNATURES.items()
        ],
        "separate_current_evidence": ["hold_notice", "private_control_wire", "mtls_edge_wire"],
        "requires_protected_owner_approval": True,
        "provider_sandbox_evidence_required": True,
        "legacy_and_runtime_acl_readback_required": True,
        "paid_activation": False,
    }
