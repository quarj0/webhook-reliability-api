"""Only disposable synthetic or isolated restored DB rehearsal. Never live."""

import os

from django.core.management import call_command
from django.db import connection, transaction
from django.db.migrations.executor import MigrationExecutor

EXPECTED = frozenset(
    """webhooks.0008_delivery_attempt_timing
webhooks.0009_workspace_monthly_plan_usage
webhooks.0010_outbound_acceptance_receipt
webhooks.0011_usagemonthly_go_events_ingested
webhooks.0012_reconcile_delivery_timing_histories
webhooks.0013_event_terminal_http_failure_status
webhooks.0014_endpoint_auto_replay_epoch
alerts.0003_recovery_alerts
alerts.0004_failurealertoutbox_go_event_id_and_more
alerts.0005_project_alert_policy
alerts.0006_workspace_alert_admission_lock
alerts.0007_notification_credits
alerts.0008_notification_activity_indexes
alerts.0009_notification_channels
alerts.0010_failure_issue_mutes
alerts.0011_alert_channel_fanout
alerts.0012_django_recovery_observations
alerts.0013_django_recovery_authority
alerts.0014_django_recovery_reservation
alerts.0012_alert_test_email_slots
alerts.0015_merge_recovery_and_email_test_slots
alerts.0016_reconcile_production_email_counter
controlplane.0005_retire_external_marketplaces
controlplane.0006_account_erasure
controlplane.0007_optional_dashboard_authenticator
controlplane.0008_billingrecord_team_allowance_window
controlplane.0009_billingrecord_verification_state
controlplane.0010_billingrecord_reserved_plan
billing.0001_initial
billing.0002_go_refund_seal
billing.0003_go_usage_observation
billing.0004_usdcheckoutquote
billing.0005_free_go_allocation
controlplane.0011_restore_dev_marketplace_schema
controlplane.0012_login_session_metadata
controlplane.0013_account_email_change
ingress.0006_shopify_provider
ingress.0007_go_managed_connections
ingress.0008_route_conditions
ingress.0009_dev_typed_route_legacy_fence
ingress.0010_reconcile_production_typed_routes
ingress.0010_native_setup_choices
ingress.0011_merge_native_setup_and_production_routes
operator_dashboard.0001_commercial_policy
support.0012_support_guest_access
webhooks.0015_endpoint_auto_replay_preference
webhooks.0016_project_django_admission_epoch
webhooks.0017_django_event_admission_fence
webhooks.0018_project_execution_environment
webhooks.0019_api_key_scope_foundation
webhooks.0020_endpoint_transport_foundation
alerts.0017_legacy_overlap_defaults
controlplane.0014_legacy_overlap_defaults
webhooks.0021_legacy_overlap_defaults
ingress.0012_legacy_overlap_defaults
billing.0006_workspaceenterprisecontract
billing.0007_creditholdnotificationhealth_creditholdexpirynotice
controlplane.0014_controltoken_login_method
controlplane.0015_saml_login_method
controlplane.0016_user_public_identity
destinations.0001_project_replay_runtime
destinations.0002_mtls_preparation
destinations.0003_inbound_mtls_credential_preparation
destinations.0004_mtls_runtime_preparation
destinations.0005_mtls_canonical_enterprise_contract
ingress.0011_dormant_testing_commissioning
ingress.0012_dev_native_source_preview_choices
ingress.0013_standard_webhooks_source
ingress.0014_testing_simulation_receipt
ingress.0015_workspace_testing_projects_and_simulations
ingress.0016_testing_workspace_resources
ingress.0017_testing_metadata_recovery
security.0001_workspace_saml_configuration
security.0002_saml_admission_state
security.0003_saml_member_revocation_fence
security.0004_backup_passkey_recovery
security.0005_workspacesamldomain
security.0006_workspacesamlconfiguration_enterprise_contract
support.0013_recovery_unverified_hold
support.0014_explicit_human_handoff
webhooks.0021_scoped_event_key_issuance
webhooks.0022_endpoint_auto_replay_policy_foundation
webhooks.0023_endpoint_signing_protocol
webhooks.0024_polling_destination_transport
webhooks.0025_scoped_project_key_issuance
webhooks.0026_scoped_project_resource_keys
ingress.0018_join_testing_and_production_histories
ingress.0019_join_legacy_defaults_and_testing_histories
controlplane.0017_join_legacy_defaults_and_login_histories
webhooks.0027_join_legacy_defaults_and_scoped_keys""".splitlines()
)


def plan():
    executor = MigrationExecutor(connection)
    executor.loader.check_consistent_history(connection)
    actions = executor.migration_plan(executor.loader.graph.leaf_nodes())
    assert not any(backward for _, backward in actions)
    return [migration.app_label + "." + migration.name for migration, _ in actions]


def require_loopback_fixture():
    """Refuse before opening a database connection; do not echo its settings."""
    cfg = connection.settings_dict
    port = str(cfg.get("PORT", ""))
    if not (
        __debug__
        and os.environ.get("R2_LOCAL_SYNTHETIC") == "1"
        and cfg.get("ENGINE") == "django.db.backends.postgresql"
        and cfg.get("NAME") == "r2_legacy_synthetic"
        and cfg.get("USER") == "fixture"
        and cfg.get("HOST") == "127.0.0.1"
        and cfg.get("OPTIONS") == {"sslmode": "disable"}
        and port == os.environ.get("R2_LEGACY_FIXTURE_PORT")
        and port.isascii() and port.isdecimal() and 1024 < int(port) <= 65535
        and not any(key.startswith("PG") for key in os.environ)
    ):
        raise RuntimeError("Run only against the explicitly bound disposable loopback fixture")


def main():
    require_loopback_fixture()
    with transaction.atomic(durable=True):
        with connection.cursor() as cur:
            cur.execute("SET LOCAL lock_timeout='5s'")
            cur.execute("SET LOCAL statement_timeout='90s'")
            cur.execute("SET LOCAL idle_in_transaction_session_timeout='120s'")
            cur.execute("SET LOCAL synchronous_commit='on'")
            cur.execute("""
            SELECT current_database(),current_setting('server_version_num'),
                   current_user=session_user,
                   current_user=(SELECT pg_get_userbyid(relowner) FROM pg_class
                     WHERE oid='public.webhooks_project'::regclass),
                   current_setting('session_replication_role')='origin',
                   (SELECT NOT rolsuper AND NOT rolbypassrls AND NOT rolcreaterole
                      AND NOT rolcreatedb AND NOT rolreplication
                      FROM pg_roles WHERE rolname=current_user)
            """)
            database, version, same_session, owner, origin, restricted = cur.fetchone()
            assert same_session and owner and origin and restricted
            assert database == "r2_legacy_synthetic"
            assert connection.connection.info.hostaddr == "127.0.0.1"
            # Local fixture guard, not the production shared host writer lock.
            cur.execute("SELECT pg_try_advisory_xact_lock(1213417296, 77)")
            assert cur.fetchone() == (True,)
        actual = plan()
        assert len(actual) == len(EXPECTED) == 90 and set(actual) == EXPECTED, (
            "Unexpected exact migration plan"
        )
        call_command("migrate", interactive=False, verbosity=0)
        assert not plan(), "Pending migration remains"
        print("PASS: 90 exact legacy/default/development and reconciliation migrations in one durable transaction")


main()
