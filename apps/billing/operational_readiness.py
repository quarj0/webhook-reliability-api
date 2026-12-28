"""Bounded current source/target readiness evidence; never a commercial grant."""

from dataclasses import dataclass
from uuid import UUID

from django.db import DatabaseError, connection, transaction

SQL_COMPONENTS = frozenset({
    "base", "router", "outbound", "inbound", "event_scope", "custom_scope",
    "replay_worker", "replay_publisher", "polling_runtime", "polling_publisher", "polling_control",
    "inbound_scope", "mtls_publisher", "mtls_inbound_publisher", "mtls_listener", "mtls_writer",
    "hold_worker", "hold_notice", "private_control_listener", "private_control_writer",
    "private_control_wire",
})
REQUIRED_COMPONENTS = SQL_COMPONENTS | {"mtls_edge_wire"}
# Historical isolated schema stages remain observable but can never be full-ready.
_LEGACY_SQL_COMPONENTS = SQL_COMPONENTS - {
    "private_control_listener", "private_control_writer", "private_control_wire",
}
_ACCEPTED_SQL_SHAPES = frozenset({
    _LEGACY_SQL_COMPONENTS,
    _LEGACY_SQL_COMPONENTS | {"private_control_listener", "private_control_writer"},
    SQL_COMPONENTS,
})


@dataclass(frozen=True)
class OperationalEvidence:
    components: frozenset[str]
    ready_components: frozenset[str]
    source_compatible: bool

    @property
    def missing(self):
        return REQUIRED_COMPONENTS - self.ready_components

    @property
    def role_and_source_ready(self):
        # Necessary, not sufficient: exact committed target configuration,
        # provider compatibility and independently approved payment remain.
        return (
            self.components == REQUIRED_COMPONENTS
            and not self.missing
            and self.source_compatible
        )


def operational_evidence(workspace_id, target_id, manifest):
    unavailable = OperationalEvidence(frozenset(), frozenset(), False)
    if connection.vendor != "postgresql":
        return unavailable
    try:
        workspace = UUID(str(workspace_id))
        target = UUID(str(target_id))
        if (
            not workspace.int or not target.int or not isinstance(manifest, str)
            or len(manifest) != 64 or any(char not in "0123456789abcdef" for char in manifest)
        ):
            return unavailable
        with transaction.atomic(), connection.cursor() as cursor:
            cursor.execute(
                "SELECT * FROM hookstride_data.versioned_billing_operational_status(%s,%s)",
                (target, manifest),
            )
            rows = cursor.fetchmany(len(SQL_COMPONENTS) + 1)
            actual_components=frozenset(row[0] for row in rows)
            if (
                len(rows) != len(actual_components)
                or actual_components not in _ACCEPTED_SQL_SHAPES
                or any(type(row[1]) is not bool for row in rows)
            ):
                return unavailable
            cursor.execute(
                "SELECT hookstride_data.versioned_billing_workspace_source_compatible(%s)",
                (workspace,),
            )
            compatible = cursor.fetchone() == (True,)
        from apps.destinations.versioned_mtls_runtime_health import verified_mtls_runtime_health

        ready_components = {kind for kind, ready in rows if ready}
        components=actual_components
        if actual_components==SQL_COMPONENTS:
            components=REQUIRED_COMPONENTS
            if verified_mtls_runtime_health(target,manifest):
                ready_components.add("mtls_edge_wire")
        return OperationalEvidence(components,frozenset(ready_components),compatible)
    except (DatabaseError, ValueError, TypeError, AttributeError):
        return unavailable
