"""Same-transaction paid delivery configuration fence, never a payment call."""

from django.db import connection

from apps.billing.go_escrow import GoEscrowConflict

SIGNATURE = "hookstride_data.versioned_paid_activation_configuration_ready(uuid,uuid,text)"


def atomic_paid_configuration_installed(cursor):
    cursor.execute("SELECT to_regprocedure(%s)", (SIGNATURE,))
    row = cursor.fetchone()
    return bool(row and row[0] is not None)


def finish_paid_activation_configuration(
    cursor, workspace_id, target_id, manifest, prepare_delivery,
):
    if not connection.in_atomic_block:
        raise GoEscrowConflict("Paid delivery configuration requires the source transaction.")
    installed = atomic_paid_configuration_installed(cursor)
    if not installed:
        if prepare_delivery is not None:
            raise GoEscrowConflict("Exact paid delivery configuration guard unavailable.")
        # Historical isolated finance-only schema retains its original
        # contract. Complete reviewed runtime readiness requires this guard.
        return
    if not callable(prepare_delivery):
        raise GoEscrowConflict("Paid activation requires atomic fleet preparation.")
    cursor.execute(
        "SELECT hookstride_data.versioned_billing_workspace_source_compatible(%s)",
        (workspace_id,),
    )
    if cursor.fetchone() != (True,):
        raise GoEscrowConflict(
            "Existing source configuration is not supported by the paid runtime."
        )
    cursor.execute("""
        SELECT to_regprocedure('hookstride_data.begin_paid_configuration(uuid,uuid,text)'),
               to_regprocedure('hookstride_data.finish_paid_configuration(uuid,uuid,text)'),
               to_regprocedure('hookstride_data.publish_atomic_paid_inbound_sources(uuid,uuid,text)')
    """)
    witnesses = cursor.fetchone()
    if any(witnesses) and not all(witnesses):
        raise GoEscrowConflict("Paid transport configuration authority is incomplete.")
    current_witness = all(witnesses)
    if current_witness:
        cursor.execute(
            "SELECT hookstride_data.begin_paid_configuration(%s,%s,%s)",
            (workspace_id, target_id, manifest),
        )
    prepare_delivery(workspace_id, target_id, manifest)
    if current_witness:
        cursor.execute(
            "SELECT hookstride_data.publish_atomic_paid_inbound_sources(%s,%s,%s)",
            (workspace_id, target_id, manifest),
        )
        cursor.execute(
            "SELECT to_regprocedure('hookstride_data.publish_atomic_paid_polling(uuid,uuid,text)')"
        )
        if cursor.fetchone()[0] is not None:
            cursor.execute(
                "SELECT hookstride_data.publish_atomic_paid_polling(%s,%s,%s)",
                (workspace_id, target_id, manifest),
            )
        cursor.execute(
            "SELECT to_regprocedure('hookstride_data.publish_atomic_paid_mtls(uuid,uuid,text)')"
        )
        if cursor.fetchone()[0] is not None:
            cursor.execute(
                "SELECT hookstride_data.publish_atomic_paid_mtls(%s,%s,%s)",
                (workspace_id, target_id, manifest),
            )
        cursor.execute(
            "SELECT to_regprocedure('hookstride_data.publish_atomic_paid_replay(uuid,uuid,text)')"
        )
        if cursor.fetchone()[0] is not None:
            cursor.execute(
                "SELECT hookstride_data.publish_atomic_paid_replay(%s,%s,%s)",
                (workspace_id, target_id, manifest),
            )
            from apps.controlplane.go_versioned_replay_refresh import mirror_atomic_paid_replay

            mirror_atomic_paid_replay(cursor, workspace_id, target_id, manifest)
    cursor.execute(
        "SELECT hookstride_data.versioned_paid_activation_configuration_ready(%s,%s,%s)",
        (workspace_id, target_id, manifest),
    )
    if cursor.fetchone() != (True,):
        raise GoEscrowConflict("Exact paid delivery configuration is not ready.")
    if current_witness:
        cursor.execute(
            "SELECT hookstride_data.finish_paid_configuration(%s,%s,%s)",
            (workspace_id, target_id, manifest),
        )
