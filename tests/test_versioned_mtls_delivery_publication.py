"""Actual disposable paid source, encrypted mTLS publication and Go TLS worker."""

import base64
import hashlib
import json
import os
import secrets
import subprocess
import tempfile
import time
from datetime import timedelta
from decimal import Decimal
from pathlib import Path
from unittest import skipUnless
from unittest.mock import patch
from urllib.parse import quote, urlencode
from uuid import uuid4

import psycopg
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID
from django.db import DatabaseError, connection, transaction
from django.test import TransactionTestCase, override_settings
from django.utils import timezone
from psycopg import sql
from psycopg.conninfo import make_conninfo

from apps.billing.custom_checkout import digest, terms_for
from apps.billing.custom_periods import pending_custom_period
from apps.billing.custom_runtime import (
    activate_paid_custom_period,
    request_custom_seal,
    reserve_pending_custom_period,
)
from apps.billing.event_plan_authority import (
    plan_price_snapshot,
    revoke_event_plan_purchase,
    versioned_purchase_terms,
)
from apps.billing.event_plan_runtime import (
    _publish_lot,
    _settle_previous_grants,
    activate_paid_event_plan,
)
from apps.billing.models import (
    BillingCheckoutIntent,
    EventPlanCheckoutPolicy,
    EventPlanCheckoutQuote,
    EventPlanPurchase,
    WorkspaceGoAllocation,
)
from apps.billing.purchase_terms import snapshot_plan
from apps.billing.usd_pricing import RateObservation
from apps.billing.views import _reconcile_verified_payment
from apps.controlplane.go_fleet_commission import commission_workspace
from apps.controlplane.go_versioned_mtls_refresh import (
    publish_versioned_workspace_inbound_mtls,
    publish_versioned_workspace_mtls,
)
from apps.controlplane.models import BillingRecord
from apps.destinations.inbound_mtls_readiness import readiness_scope
from apps.destinations.models import EndpointMTLSCredential, InboundMTLSCredential
from apps.destinations.mtls_credentials import (
    encrypt_client_identity,
    receiver_url_digest,
    validate_client_identity,
)
from apps.destinations.mtls_entitlement import binding_fields, mtls_contract
from apps.webhooks.models import Account, APIKey, Endpoint
from tests import test_custom_checkout_authority as checkout
from tests import test_event_plan_checkout_authority as event_checkout
from tests.test_billing_payment_intents import initialize
from tests.test_destination_mtls_preparation import identity

ROOT = Path(__file__).resolve().parents[1]
ROLES = (
    "versioned_mtls_publisher_fixture",
    "versioned_mtls_worker_fixture",
    "versioned_mtls_legacy_fixture",
    "versioned_mtls_config_fixture",
    "versioned_mtls_base_fixture",
    "event_plan_outbound_fixture",
)
SOURCE_METADATA_ROLE = "versioned_mtls_source_metadata_fixture"
INBOUND_ROLES = (
    "versioned_mtls_client_publisher_fixture",
    "versioned_mtls_client_listener_fixture",
    "versioned_mtls_client_writer_fixture",
)


@checkout.CONFIG
@override_settings(WEBHOOK_INGRESS_ENCRYPTION_KEY=base64.urlsafe_b64encode(b"m" * 32).decode())
class VersionedMTLSDeliveryPublicationTests(TransactionTestCase):
    preview = checkout.CustomCheckoutAuthorityTests.preview
    quote = checkout.CustomCheckoutAuthorityTests.quote
    accepted = checkout.CustomCheckoutAuthorityTests.accepted
    intent = checkout.CustomCheckoutAuthorityTests.intent
    provider_verification = checkout.CustomCheckoutAuthorityTests.provider_verification

    def setUp(self):
        if self._testMethodName in (
            "test_actual_flex_mtls_source_publisher_leaf_revoke_and_worker",
            "test_actual_team_mtls_source_publisher_leaf_revoke_and_worker",
            "test_actual_team_mtls_funded_entitlement_after_period_lapse",
            "test_actual_flex_versioned_client_mtls",
            "test_actual_team_versioned_client_mtls",
        ):
            event_checkout.EventPlanFixture.setUp(self)
            self.preview = event_checkout.EventPlanFixture.preview.__get__(self)
            self.quote = event_checkout.EventPlanFixture.quote.__get__(self)
            self.accept = event_checkout.EventPlanFixture.accept.__get__(self)
            self.pay = event_checkout.EventPlanFixture.pay.__get__(self)
            self.verified_payment = event_checkout.EventPlanFixture.verified_payment.__get__(self)
        else:
            checkout.CustomCheckoutAuthorityTests.setUp(self)

    def tearDown(self):
        cfg = connection.settings_dict
        self.assertEqual((cfg["HOST"], cfg["NAME"]), ("127.0.0.1", "test_hookstride_source_test"))
        self.assertEqual(os.environ.get("RUNNER_ENVIRONMENT"), "github-hosted")
        with connection.cursor() as cursor:
            cursor.execute("DROP SCHEMA IF EXISTS hookstride_data CASCADE")
            for role in (*ROLES, *INBOUND_ROLES, SOURCE_METADATA_ROLE):
                cursor.execute("SELECT EXISTS(SELECT FROM pg_roles WHERE rolname=%s)", (role,))
                if cursor.fetchone()[0]:
                    cursor.execute(f"DROP OWNED BY {role}")
                    cursor.execute(f"DROP ROLE {role}")
        super().tearDown()

    @skipUnless(os.environ.get("HOOKSTRIDE_CUSTOM_TEST_GO_BINARY"), "requires actual disposable Go")
    def test_actual_custom_mtls_source_publisher_leaf_revoke_and_worker(self):
        self._prove_actual_mtls("custom")

    @skipUnless(os.environ.get("HOOKSTRIDE_CUSTOM_TEST_GO_BINARY"), "requires actual disposable Go")
    def test_actual_flex_mtls_source_publisher_leaf_revoke_and_worker(self):
        self._prove_actual_mtls("flex")

    @skipUnless(os.environ.get("HOOKSTRIDE_CUSTOM_TEST_GO_BINARY"), "requires actual disposable Go")
    def test_actual_team_mtls_source_publisher_leaf_revoke_and_worker(self):
        self._prove_actual_mtls("team")

    @skipUnless(os.environ.get("HOOKSTRIDE_CUSTOM_TEST_GO_BINARY"), "requires actual disposable Go")
    def test_actual_team_mtls_funded_entitlement_after_period_lapse(self):
        self._prove_actual_mtls("team", lapse=True)

    @skipUnless(os.environ.get("HOOKSTRIDE_CUSTOM_TEST_GO_BINARY"), "requires actual disposable Go")
    def test_actual_flex_versioned_client_mtls(self):
        self._prove_actual_mtls("flex", inbound=True)

    @skipUnless(os.environ.get("HOOKSTRIDE_CUSTOM_TEST_GO_BINARY"), "requires actual disposable Go")
    def test_actual_team_versioned_client_mtls(self):
        self._prove_actual_mtls("team", inbound=True)

    @skipUnless(os.environ.get("HOOKSTRIDE_CUSTOM_TEST_GO_BINARY"), "requires actual disposable Go")
    def test_actual_custom_versioned_client_mtls(self):
        self._prove_actual_mtls("custom", inbound=True)

    def _historical_team_purchase(self, project, target):
        # Same immutable source/target historical fixture pattern as reviewed
        # receipt-time retention: no disabled guards or historical provider call.
        with (
            patch(event_checkout.RUNTIME, return_value=True),
            patch(
                event_checkout.RATE,
                return_value=RateObservation(Decimal("10"), timezone.now()),
            ),
        ):
            response = self.quote("team", 250_000)
        self.assertEqual(response.status_code, 201, response.data)
        current = EventPlanCheckoutQuote.objects.get(pk=response.data["quote_id"])
        history = timezone.now() - timedelta(days=30) + timedelta(seconds=25)
        observed = history - timedelta(seconds=2)
        policy = EventPlanCheckoutPolicy.objects.create(
            plan_code="team", revision=2, approval_reference="synthetic-mtls-history",
            approved_at=history-timedelta(hours=2), effective_from=history-timedelta(hours=1),
            effective_until=history+timedelta(hours=1),
            catalog_revision=current.policy.catalog_revision,
            terms_version=current.policy.terms_version, settlement_currency=current.currency,
            fx_source=current.policy.fx_source, tax_mode=current.policy.tax_mode,
            integration_identity=current.policy.integration_identity,
            runtime_manifest_digest=current.policy.runtime_manifest_digest,
        )
        quote = EventPlanCheckoutQuote(
            workspace_id=current.workspace_id, project_id=current.project_id,
            owner_id=current.owner_id, policy=policy, preview_digest=uuid4().hex*2,
            owner_identity=current.owner_identity, selection=current.selection,
            amount_usd_cents=current.amount_usd_cents, amount_minor=current.amount_minor,
            currency=current.currency, fx_ghs_per_usd=current.fx_ghs_per_usd,
            fx_observed_at=observed-timedelta(seconds=2),
            issued_at=observed-timedelta(seconds=1), expires_at=observed+timedelta(minutes=5),
        )
        quote.terms_digest = digest(terms_for(quote))
        quote.save()
        with patch("django.utils.timezone.now", return_value=observed):
            record = BillingRecord.objects.create(
                subscription=project.subscription, provider="direct",
                external_id=f"whr-plan-v2-{uuid4().hex}", plan_code="team",
                amount_minor=quote.amount_minor, currency=quote.currency,
                status="succeeded", provider_status="success", occurred_at=observed,
                reserved_plan=snapshot_plan(plan_price_snapshot(quote)),
                purchase_terms=versioned_purchase_terms(quote),
            )
            intent = BillingCheckoutIntent.objects.create(
                subscription=project.subscription, owner=self.owner, charge=record,
                key_digest=uuid4().hex*2, request_digest=uuid4().hex*2,
                integration_identity=policy.integration_identity, state="ready",
                authorization_url="https://example.invalid/synthetic",
            )
        quote.intent = intent
        quote.save(update_fields=["intent"])
        purchase = EventPlanPurchase.objects.create(
            workspace_id=current.workspace_id, quote=quote, record=record, plan_code="team",
            credit_units=250_000, project_limit=10, retention_days=90,
            payload_policy="payload-64kib-v1", provider_paid_at=observed, verified_at=observed,
            activation_deadline=observed+timedelta(minutes=15),
        )
        with transaction.atomic(), connection.cursor() as cursor:
            cursor.execute(
                "SELECT pg_advisory_xact_lock(hashtextextended(%s,0))",
                (f"hookstride-go-escrow:{project.account_id}",),
            )
            Account.objects.select_for_update().get(pk=project.account_id)
            _settle_previous_grants(cursor, project.account_id, target)
            purchase.activated_at = history
            purchase.period_starts_at = history
            purchase.period_ends_at = history + timedelta(hours=720)
            purchase.activation_digest = hashlib.sha256(purchase.pk.bytes).hexdigest()
            purchase.save(update_fields=[
                "activated_at", "period_starts_at", "period_ends_at", "activation_digest",
            ])
            _publish_lot(cursor, purchase, target, [project.pk])
        return purchase

    def _prove_actual_mtls(self, plan, *, lapse=False, inbound=False):
        publisher, worker, legacy, config_publisher, base, outbound = ROLES
        cfg = connection.settings_dict
        self.assertEqual((cfg["HOST"], cfg["NAME"]), ("127.0.0.1", "test_hookstride_source_test"))
        self.assertEqual(os.environ.get("RUNNER_ENVIRONMENT"), "github-hosted")
        owner = make_conninfo(
            host=cfg["HOST"],
            port=cfg["PORT"],
            dbname=cfg["NAME"],
            user=cfg["USER"],
            password=cfg["PASSWORD"],
            sslmode="disable",
        )
        binary = os.environ["HOOKSTRIDE_CUSTOM_TEST_GO_BINARY"]
        self.assertTrue(Path(binary).is_file())
        subprocess.run(
            [binary, "init-schema"],
            check=True,
            timeout=20,
            capture_output=True,
            env={"HOOKSTRIDE_DATA_PLANE_DATABASE_URL": owner, "PATH": os.defpath},
        )
        with connection.cursor() as cursor:
            # Exact parent target source files are installed only in this
            # disposable fixture, not in normal initialization or a live DB.
            for filename in (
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
                "custom_scope_publisher.sql",
                "custom_delivery_authority.sql",
                "common_versioned_delivery_prune.sql",
                "custom_billing_router_witness.sql",
                "versioned_billing_router.sql",
                "versioned_billing_role_heartbeat.sql",
                "versioned_billing_connection_identity.sql",
                "versioned_delivery_project_commission.sql",
                "inbound_mtls_bound.sql",
                "inbound_mtls_publish.sql",
                "delivery_mtls_authority.sql",
                "versioned_mtls_delivery_publication.sql",
                "versioned_mtls_funded_continuity.sql",
                "versioned_mtls_client_ingress.sql",
                "versioned_mtls_client_readiness.sql",
                "versioned_saml_commercial_authority.sql",
            ):
                cursor.execute((ROOT / "dataplane" / filename).read_text())
            roles = (*ROLES, *INBOUND_ROLES) if inbound else ROLES
            for login in roles:
                cursor.execute(
                    f"CREATE ROLE {login} LOGIN NOINHERIT PASSWORD 'synthetic-mtls-versioned'"
                )
                cursor.execute(f"GRANT USAGE ON SCHEMA hookstride_data TO {login}")
            for login in (worker, legacy):
                cursor.execute(
                    "GRANT SELECT ON hookstride_data.projects,hookstride_data.destinations,"
                    "hookstride_data.destination_delivery,hookstride_data.delivery_outbox,"
                    f"hookstride_data.events TO {login}"
                )
                cursor.execute(
                    "GRANT UPDATE(lease_token,available_at,completed_attempts,"
                    "payload_contract_snapshot)"
                    f" ON hookstride_data.delivery_outbox TO {login}"
                )
                cursor.execute(f"GRANT DELETE ON hookstride_data.delivery_outbox TO {login}")
                cursor.execute(f"GRANT INSERT ON hookstride_data.delivery_attempts TO {login}")
                cursor.execute(f"GRANT UPDATE(status) ON hookstride_data.events TO {login}")
            cursor.execute(
                "GRANT EXECUTE ON FUNCTION hookstride_data.prune_commissioned_history(uuid)"
                f" TO {worker}"
            )
            for login in (publisher, worker, base, outbound):
                cursor.execute(
                    "GRANT EXECUTE ON FUNCTION "
                    "hookstride_data.versioned_billing_connection_identity()"
                    f" TO {login}"
                )
            cursor.execute(
                "GRANT EXECUTE ON FUNCTION hookstride_data.publish_versioned_mtls_delivery"
                "(uuid,text,uuid,bigint) "
                f"TO {publisher}"
            )
            for signature in (
                "custom_dispatch_authorize(uuid,uuid,uuid,uuid)",
                "verify_mtls_delivery_claim(uuid,uuid,uuid,uuid,uuid,uuid,bytea)",
                "verify_versioned_mtls_delivery_claim(uuid,uuid,uuid,uuid,uuid,uuid,bytea,text)",
            ):
                cursor.execute(f"GRANT EXECUTE ON FUNCTION hookstride_data.{signature} TO {worker}")
            for signature in (
                "event_plan_accept_outbound(bytea,text,text,text,jsonb,uuid,boolean)",
                "versioned_billing_role_heartbeat(text,uuid,text)",
            ):
                cursor.execute(
                    f"GRANT EXECUTE ON FUNCTION hookstride_data.{signature} TO {outbound}"
                )
            if inbound:
                inbound_publisher, inbound_listener, inbound_writer = INBOUND_ROLES
                for login in INBOUND_ROLES:
                    for signature in (
                        "versioned_billing_connection_identity()",
                        "versioned_mtls_inbound_role_state(text)",
                    ):
                        cursor.execute(
                            f"GRANT EXECUTE ON FUNCTION hookstride_data.{signature} TO {login}"
                        )
                for login, signature in (
                    (inbound_publisher, "publish_versioned_mtls_inbound(uuid,text,uuid,bigint)"),
                    (inbound_listener, "lookup_versioned_mtls_binding(bytea,bytea)"),
                    (inbound_listener, "check_versioned_mtls_client_readiness("
                     "uuid,uuid,uuid,text,uuid,bigint,text)"),
                    (inbound_listener, "observe_versioned_mtls_client_binding("
                     "bytea,bytea,bytea,uuid,uuid,uuid)"),
                    (inbound_writer, "versioned_mtls_request_token("
                     "bytea,bytea,bytea,bytea,uuid,uuid,text,uuid)"),
                    (inbound_writer, "versioned_mtls_accept_outbound("
                     "bytea,bytea,bytea,bytea,uuid,uuid,text,uuid,text,text,text,jsonb,boolean)"),
                ):
                    cursor.execute(
                        f"GRANT EXECUTE ON FUNCTION hookstride_data.{signature} TO {login}"
                    )
            cursor.execute(
                "INSERT INTO hookstride_data.compatible_delivery_logins VALUES(%s::regrole::oid)",
                (worker,),
            )
            cursor.execute(
                "SELECT id FROM hookstride_data.workspace_escrow_authority WHERE singleton"
            )
            target = cursor.fetchone()[0]
            manifest = self.policy.runtime_manifest_digest if plan == 'custom' else 'b' * 64
            cursor.execute(
                """INSERT INTO hookstride_data.versioned_billing_connection_pin
                    (singleton,base_login_oid,target_id,runtime_manifest_digest,database_oid,
                     system_identifier_sha256,server_address,server_port,commissioning_until)
                   SELECT true,%s::regrole::oid,%s,%s,d.oid,
                      encode(sha256(convert_to(c.system_identifier::text,'UTF8')),'hex'),
                      inet_server_addr(),inet_server_port(),clock_timestamp()+interval '1 hour'
                   FROM pg_database d CROSS JOIN pg_control_system() c
                   WHERE d.datname=current_database()""",
                (base, target, manifest),
            )
            commissions = [
                ("mtls_publisher", publisher),
                ("replay_worker", worker),
                ("outbound", outbound),
            ]
            if inbound:
                commissions.extend(zip(
                    ("mtls_inbound_publisher", "mtls_listener", "mtls_writer"),
                    INBOUND_ROLES, strict=True,
                ))
            for kind, login in commissions:
                cursor.execute(
                    """INSERT INTO hookstride_data.versioned_billing_role_commission
                       (kind,login_oid,target_id,runtime_manifest_digest,commissioning_until)
                       VALUES(%s,%s::regrole::oid,%s,%s,clock_timestamp()+interval '1 hour')""",
                    (kind, login, target, manifest),
                )
            cursor.execute(
                "INSERT INTO hookstride_data.event_plan_outbound_runtime "
                "VALUES(true,%s::regrole::oid,%s,%s,clock_timestamp()-interval '1 second')",
                (outbound, target, manifest),
            )
        project = self.project
        workspace = project.account_id
        project.django_admission_epoch = uuid4()
        project.save(update_fields=["django_admission_epoch"])
        old = WorkspaceGoAllocation.objects.create(
            workspace_id=workspace,
            target_id=target,
            epoch=1,
            month=timezone.now().date().replace(day=1),
            source=WorkspaceGoAllocation.Source.FREE,
            expires_at=timezone.now() + timedelta(days=1),
            units=50000,
            project_ids=[str(project.pk)],
        )
        with connection.cursor() as cursor:
            cursor.execute(
                "INSERT INTO hookstride_data.projects(id,active,monthly_limit,config_expires_at) "
                "VALUES(%s,true,50000,clock_timestamp()+interval '5 minutes')",
                (project.pk,),
            )
            cursor.execute(
                "INSERT INTO hookstride_data.workspace_intake_projects(project_id,workspace_id) "
                "VALUES(%s,%s)",
                (project.pk, workspace),
            )
            cursor.execute(
                "INSERT INTO hookstride_data.workspace_intake_grants "
                "(workspace_id,month,allocation_id,allocation_epoch,allocated,expires_at) "
                "VALUES(%s,%s,%s,1,50000,%s)",
                (workspace, old.month, old.pk, old.expires_at),
            )
            cursor.execute(
                "INSERT INTO hookstride_data.workspace_intake_grant_projects "
                "(allocation_id,project_id) VALUES(%s,%s)",
                (old.pk, project.pk),
            )
            cursor.execute(
                "UPDATE hookstride_data.projects SET delivery_publisher_login=%s::regrole::oid "
                "WHERE id=%s",
                (config_publisher, project.pk),
            )
            cursor.execute(
                "SELECT hookstride_data.commission_delivery_claim_login(%s,%s::name,%s::name)",
                (project.pk, worker, legacy),
            )
            cursor.execute(
                "UPDATE hookstride_data.projects SET delivery_authority_handoff_epoch=%s,"
                "delivery_authority_allocation_id=%s,delivery_authority_grant_epoch=1 WHERE id=%s",
                (project.django_admission_epoch, old.pk, project.pk),
            )
            cursor.execute(
                "INSERT INTO hookstride_data.managed_inbound_authority(project_id,expires_at) "
                "VALUES(%s,clock_timestamp()+interval '5 minutes')",
                (project.pk,),
            )
        if plan == "custom":
            with (
                patch(checkout.RUNTIME, return_value=True),
                patch(checkout.INITIALIZE, side_effect=initialize),
                patch(checkout.RATE, return_value=RateObservation(Decimal("10"), timezone.now())),
            ):
                quoted = self.quote()
                self.assertEqual(quoted.status_code, 201, quoted.data)
                response = self.intent(quoted.data)
                self.assertEqual(response.status_code, 201, response.data)
            charge = BillingRecord.objects.get()
            with patch(checkout.VERIFY, return_value=self.provider_verification(charge)):
                self.assertEqual(_reconcile_verified_payment(charge.external_id), "succeeded")
            period = pending_custom_period(workspace)
            allocation = reserve_pending_custom_period(
                workspace_id=workspace, period_id=period.pk, target_id=target
            )
            with connection.cursor() as cursor:
                cursor.execute(
                    """INSERT INTO hookstride_data.custom_period_preparations
                       (period_id,workspace_id,target_id,billing_record_id,project_ids,allocated,project_limit,
                        retention_days,delivery_capacity_per_second,payload_policy,terms_sha256,
                        runtime_manifest_digest,expires_at)
                       VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,
                           clock_timestamp()+interval '5 minutes')""",
                    (
                        period.pk,
                        workspace,
                        target,
                        period.record_id,
                        [project.pk],
                        period.credit_units,
                        period.project_limit,
                        period.retention_days,
                        period.delivery_capacity_per_second,
                        period.payload_policy,
                        allocation.terms_digest,
                        allocation.runtime_manifest_digest,
                    ),
                )
            with patch("apps.billing.custom_runtime.activation_runtime_ready", return_value=True):
                activate_paid_custom_period(workspace_id=workspace, period_id=period.pk)
            period.refresh_from_db()
            self.assertIsNotNone(period.contract_id)
        elif lapse:
            purchase = self._historical_team_purchase(project, target)
        else:
            with (
                patch(event_checkout.RUNTIME, return_value=True),
                patch(event_checkout.INITIALIZE, side_effect=initialize),
                patch(
                    event_checkout.RATE,
                    return_value=RateObservation(Decimal("10"), timezone.now()),
                ),
            ):
                quoted = self.quote(plan, 25_000 if plan == "flex" else 250_000)
                self.assertEqual(quoted.status_code, 201, quoted.data)
                response = self.pay(quoted.data)
                self.assertEqual(response.status_code, 201, response.data)
            charge = BillingRecord.objects.get()
            with patch(event_checkout.VERIFY, return_value=self.verified_payment(charge)):
                self.assertEqual(_reconcile_verified_payment(charge.external_id), "succeeded")
            purchase = EventPlanPurchase.objects.get(record=charge)
            with patch(
                "apps.billing.event_plan_runtime.activation_runtime_ready", return_value=True,
            ):
                purchase = activate_paid_event_plan(
                    workspace_id=workspace, purchase_id=purchase.pk, target_id=target,
                )
            self.assertIsNotNone(purchase.activated_at)
        project.refresh_from_db()
        if not lapse:
            from apps.security.models import WorkspaceSAMLConfiguration
            from apps.security.saml_entitlement import saml_contract, workspace_saml_authority

            saml = workspace_saml_authority(workspace)
            if plan == "flex":
                self.assertIsNone(saml)
            else:
                self.assertIsNotNone(saml)
                configuration = WorkspaceSAMLConfiguration.objects.create(
                    account_id=workspace, **saml.binding(),
                )
                self.assertEqual(saml_contract(configuration), saml)
                if plan == "custom":
                    self.assertEqual(saml.enterprise_contract_id, period.contract_id)
                    self.assertEqual(saml.valid_until, period.ends_at)
                else:
                    self.assertEqual(saml.versioned_team_purchase_id, purchase.pk)
                    self.assertEqual(
                        saml.versioned_team_activation_digest, purchase.activation_digest,
                    )
                    self.assertEqual(saml.valid_until, purchase.period_ends_at)
                    configuration.versioned_team_activation_digest = "f" * 64
                    self.assertIsNone(saml_contract(configuration))
                    configuration.refresh_from_db()
                wrong_scope = WorkspaceSAMLConfiguration(
                    account_id=uuid4(), **saml.binding(),
                )
                self.assertIsNone(saml_contract(wrong_scope))
                # Purchased SAML authority survives a short delivery-publisher
                # lease outage, unlike new event admission.
                with transaction.atomic(), connection.cursor() as cursor:
                    if plan == "custom":
                        cursor.execute(
                            "UPDATE hookstride_data.custom_period_grants SET authority_until=NULL "
                            "WHERE period_id=%s", (period.pk,),
                        )
                    else:
                        cursor.execute(
                            "UPDATE hookstride_data.event_plan_meter_lots "
                            "SET authority_until=clock_timestamp()+interval '1 second' "
                            "WHERE purchase_id=%s", (purchase.pk,),
                        )
                        time.sleep(1.1)
                    self.assertEqual(saml_contract(configuration), saml)
                    transaction.set_rollback(True)
                # Actual paid-source immediate revoke is visible even though
                # an old SAML configuration and target snapshot still exist.
                with transaction.atomic():
                    if plan == "custom":
                        request_custom_seal(workspace_id=workspace, period_id=period.pk)
                    else:
                        revoke_event_plan_purchase(purchase.record)
                    self.assertIsNone(saml_contract(configuration))
                    transaction.set_rollback(True)
        authority = mtls_contract(project)
        self.assertIsNotNone(authority)
        binding = binding_fields(authority)
        if plan != "custom":
            self.assertEqual(binding["versioned_purchase_id"], purchase.pk)
            self.assertIsNone(binding["enterprise_contract_id"])
        if inbound:
            self._prove_client_listener(
                project, binding, authority, owner, target, manifest,
                worker, legacy, config_publisher,
                period.pk if plan == "custom" else purchase.pk, plan,
            )
            return
        endpoint = Endpoint.objects.create(
            project=project,
            name="Synthetic required mTLS",
            url="https://receiver.example/receive",
            auto_replay_preference=False,
        )
        ordinary = Endpoint.objects.create(
            project=project, name="Ordinary HTTPS", url="https://example.org/ordinary"
        )
        material = identity()
        meta = validate_client_identity(**material, now=timezone.now())
        generation = uuid4()
        cred = EndpointMTLSCredential.objects.create(
            endpoint=endpoint,
            **binding,
            generation=generation,
            required_at=timezone.now(),
            certificate_fingerprint=meta.fingerprint,
            receiver_url_digest=receiver_url_digest(endpoint.url),
            valid_from=meta.valid_from,
            valid_until=meta.valid_until,
            credential_ciphertext=encrypt_client_identity(
                endpoint, generation, **material, **binding
            ),
        )
        _, raw = APIKey.issue(project=project, name="Scoped paid mTLS intake fixture")
        key = hashlib.sha256(raw.encode()).digest()
        ca = os.environ["HOOKSTRIDE_BILLING_ROUTER_TEST_CA"]

        def tls(login):
            query = urlencode({"sslmode": "verify-full", "sslrootcert": ca})
            return (
                f"postgresql://{quote(login, safe='')}:synthetic-mtls-versioned@"
                f"{cfg['HOST']}:{cfg['PORT']}/{quote(cfg['NAME'], safe='')}?{query}"
            )

        def commission():
            with psycopg.connect(owner, autocommit=True) as db:
                return commission_workspace(
                    db,
                    workspace_id=workspace,
                    expected_target_id=target,
                    worker_login=worker,
                    legacy_login=legacy,
                    publisher_login=config_publisher,
                    delivery_key=b"d" * 32,
                    inbound_key=b"i" * 32,
                )

        def publish():
            with (
                psycopg.connect(owner, autocommit=True) as db,
                psycopg.connect(tls(publisher), autocommit=True) as pub,
            ):
                return publish_versioned_workspace_mtls(
                    db, pub, workspace, expected_target_id=target
                )

        self.assertEqual(commission(), "draining")
        with connection.cursor() as cursor:
            cursor.execute(
                """SELECT NOT d.active,m.mtls_required,octet_length(m.config),
                   stage.sealed_digest=sha256(stage.sealed_blob),
                   stage.transaction_id=base.transaction_id
                   FROM hookstride_data.destinations d
                   JOIN hookstride_data.destination_delivery m
                    ON m.project_id=d.project_id AND m.destination_id=d.id
                   JOIN hookstride_data.versioned_mtls_delivery_preparation stage
                    ON stage.project_id=d.project_id
                    AND stage.destination_id=d.id
                   JOIN hookstride_data.versioned_delivery_configuration_receipt base
                    ON base.project_id=d.project_id
                   WHERE d.project_id=%s AND d.id=%s""",
                (project.pk, endpoint.pk),
            )
            self.assertEqual(cursor.fetchone(), (True, True, 0, True, True))
            cursor.execute(
                "SELECT active FROM hookstride_data.destinations WHERE project_id=%s AND id=%s",
                (project.pk, ordinary.pk),
            )
            self.assertEqual(cursor.fetchone(), (True,))
        self.assertEqual(publish(), 1)
        # Independent specialized login receives no ordinary table authority.
        with (
            psycopg.connect(tls(publisher), autocommit=True) as pub,
            self.assertRaises(psycopg.errors.InsufficientPrivilege),
        ):
            pub.execute(
                "UPDATE hookstride_data.destination_delivery SET expires_at=expires_at "
                "WHERE project_id=%s AND destination_id=%s", (project.pk, ordinary.pk)
            )
        with (
            psycopg.connect(tls(worker), autocommit=True) as claim,
            self.assertRaises(psycopg.errors.InsufficientPrivilege),
        ):
            claim.execute(
                "SELECT hookstride_data.publish_versioned_mtls_delivery(%s,%s,%s,1)",
                (target, manifest, project.pk)
            )
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT hookstride_data.versioned_mtls_delivery_current(%s,%s)",
                (project.pk, endpoint.pk),
            )
            self.assertEqual(cursor.fetchone(), (True,))
            cursor.execute(
                "SELECT leaf_fingerprint,authority_kind "
                "FROM hookstride_data.versioned_mtls_delivery_receipt "
                "WHERE project_id=%s AND destination_id=%s",
                (project.pk, endpoint.pk),
            )
            self.assertEqual(
                cursor.fetchone(),
                (meta.fingerprint, 'custom' if plan == 'custom' else 'paid_purchase'),
            )
        with self.assertRaises(DatabaseError), transaction.atomic(), connection.cursor() as cursor:
            cursor.execute(
                "UPDATE hookstride_data.versioned_mtls_delivery_receipt SET expires_at=expires_at "
                "WHERE project_id=%s AND destination_id=%s",
                (project.pk, endpoint.pk),
            )

        def accepted(tag):
            with psycopg.connect(tls(outbound), autocommit=True) as out:
                out.execute(
                    "SELECT hookstride_data.versioned_billing_role_heartbeat('outbound',%s,%s)",
                    (target, manifest),
                )
                result = out.execute(
                    "SELECT * FROM hookstride_data.event_plan_accept_outbound"
                    "(%s,%s,%s,%s,%s::jsonb,NULL::uuid,false)",
                    (
                        key,
                        str(endpoint.pk),
                        tag,
                        json.dumps(
                            [
                                {
                                    "endpoint": str(endpoint.pk),
                                    "event_type": "fixture.mtls",
                                    "payload": 1,
                                }
                            ]
                        ),
                        json.dumps({str(endpoint.pk): "1"}),
                    ),
                ).fetchone()
                self.assertFalse(result[1])
                return result[0][0]["id"]

        first, second = accepted("actual-mtls-one"), accepted("actual-mtls-two")
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT count(*) FROM hookstride_data.versioned_mtls_funded_entitlement "
                "WHERE event_id IN (%s,%s)", (first, second)
            )
            self.assertEqual(cursor.fetchone(), (2,))
        with self.assertRaises(DatabaseError), transaction.atomic(), connection.cursor() as cursor:
            cursor.execute(
                "DELETE FROM hookstride_data.versioned_mtls_funded_entitlement WHERE event_id=%s",
                (first,),
            )
        if lapse:
            with connection.cursor() as cursor:
                cursor.execute(
                    "SELECT pg_sleep(greatest(0,extract(epoch FROM %s-clock_timestamp()))+0.1)",
                    (purchase.period_ends_at,),
                )
            self.assertIsNone(mtls_contract(project))
            self.assertEqual(commission(), "draining")
            self.assertEqual(publish(), 1)
            with connection.cursor() as cursor:
                cursor.execute(
                    "SELECT funded_only,hookstride_data.versioned_mtls_delivery_current(%s,%s) "
                    "FROM hookstride_data.versioned_mtls_delivery_receipt "
                    "WHERE project_id=%s AND destination_id=%s",
                    (project.pk, endpoint.pk, project.pk, endpoint.pk),
                )
                self.assertEqual(cursor.fetchone(), (True, False))
            with self.assertRaises(psycopg.Error):
                accepted("post-paid-period-lapse-no-debit")
        runner = os.environ["HOOKSTRIDE_VERSIONED_OUTBOUND_TEST_BINARY"]
        result = subprocess.run(
            [runner, "-test.run", "^TestActualVersionedMTLSDelivery$", "-test.v"],
            env={
                "PATH": os.defpath,
                "RUNNER_ENVIRONMENT": "github-hosted",
                "HOOKSTRIDE_VERSIONED_MTLS_WORKER_DSN": tls(worker),
                "HOOKSTRIDE_VERSIONED_MTLS_OWNER_DSN": owner,
                "HOOKSTRIDE_VERSIONED_MTLS_PROJECT": str(project.pk),
                "HOOKSTRIDE_VERSIONED_MTLS_DESTINATION": str(endpoint.pk),
                "HOOKSTRIDE_VERSIONED_MTLS_FIRST": str(first),
                "HOOKSTRIDE_VERSIONED_MTLS_SECOND": str(second),
            },
            capture_output=True,
            text=True,
            timeout=50,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stdout[-3000:] + result.stderr[-1000:])
        self.assertIn("--- PASS: TestActualVersionedMTLSDelivery", result.stdout)
        cred.refresh_from_db()
        self.assertIsNotNone(cred.revoked_at)
        with self.assertRaises(psycopg.Error):
            accepted("post-revocation-no-debit")
        self.assertEqual(commission(), "draining")
        self.assertEqual(publish(), 0)
        with connection.cursor() as cursor:
            if plan == "custom":
                cursor.execute(
                    "SELECT consumed FROM hookstride_data.custom_period_grants WHERE period_id=%s",
                    (period.pk,),
                )
            else:
                cursor.execute(
                    "SELECT consumed FROM hookstride_data.event_plan_meter_lots "
                    "WHERE purchase_id=%s",
                    (purchase.pk,),
                )
            self.assertEqual(cursor.fetchone(), (2,))
            cursor.execute(
                "SELECT d.active,m.mtls_required,octet_length(m.config) "
                "FROM hookstride_data.destinations d JOIN hookstride_data.destination_delivery m "
                "ON m.project_id=d.project_id AND m.destination_id=d.id "
                "WHERE d.project_id=%s AND d.id=%s",
                (project.pk, endpoint.pk),
            )
            self.assertEqual(cursor.fetchone(), (False, True, 0))


    def _prove_client_listener(
        self, project, binding, authority, owner, target, manifest,
        worker, legacy, config_publisher, paid_id, plan,
    ):
        workspace = project.account_id
        endpoint = Endpoint.objects.create(project=project, name="Client mTLS HTTPS one",
                                           url="https://example.org/one")
        second = Endpoint.objects.create(project=project, name="Client mTLS HTTPS two",
                                         url="https://example.org/two")
        now = timezone.now()
        ca_key = ec.generate_private_key(ec.SECP256R1())
        ca_name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Disposable client CA")])
        ca = (
            x509.CertificateBuilder().subject_name(ca_name).issuer_name(ca_name)
            .public_key(ca_key.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(now-timedelta(minutes=1)).not_valid_after(now+timedelta(hours=2))
            .add_extension(x509.BasicConstraints(ca=True,path_length=0),critical=True)
            .add_extension(x509.KeyUsage(False,False,False,False,False,True,True,False,False),
                           critical=True)
            .sign(ca_key,hashes.SHA256())
        )

        def leaf():
            key = ec.generate_private_key(ec.SECP256R1())
            certificate = (
                x509.CertificateBuilder()
                .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME,"Fixture client")]))
                .issuer_name(ca_name).public_key(key.public_key())
                .serial_number(x509.random_serial_number())
                .not_valid_before(now-timedelta(minutes=1)).not_valid_after(now+timedelta(hours=1))
                .add_extension(x509.BasicConstraints(ca=False,path_length=None),critical=True)
                .add_extension(x509.KeyUsage(True,False,False,False,False,False,False,False,False),
                               critical=True)
                .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.CLIENT_AUTH]),critical=False)
                .sign(ca_key,hashes.SHA256())
            )
            return certificate,key

        certificate,key = leaf()
        wrong_cert,wrong_key = leaf()
        token = "whmtls_" + secrets.token_hex(32)
        internal = secrets.token_hex(32)
        credential = InboundMTLSCredential.objects.create(
            project=project, account_id=workspace,
            environment="production", name="Synthetic client",
            external_digest=hashlib.sha256(token.encode()).hexdigest(), internal_digest=internal,
            masked_key="whmtls_fixture",
            certificate_fingerprint=certificate.fingerprint(hashes.SHA256()).hex(),
            certificate_expires_at=certificate.not_valid_after_utc,
            expires_at=min(certificate.not_valid_after_utc,authority.valid_until),
            **binding,
        )
        cfg = connection.settings_dict
        ca_file = os.environ["HOOKSTRIDE_BILLING_ROUTER_TEST_CA"]

        def tls(login):
            query = urlencode({"sslmode": "verify-full", "sslrootcert": ca_file})
            return (
                f"postgresql://{quote(login, safe='')}:synthetic-mtls-versioned@"
                f"{cfg['HOST']}:{cfg['PORT']}/{quote(cfg['NAME'], safe='')}?{query}"
            )

        with psycopg.connect(owner, autocommit=True) as db:
            self.assertEqual(commission_workspace(
                db, workspace_id=workspace, expected_target_id=target,
                worker_login=worker, legacy_login=legacy, publisher_login=config_publisher,
                delivery_key=b"d"*32, inbound_key=b"i"*32,
            ), "refreshed")
        publisher, reader, writer = INBOUND_ROLES

        def publish():
            with (
                psycopg.connect(owner, autocommit=True) as db,
                psycopg.connect(tls(publisher), autocommit=True) as role,
            ):
                return publish_versioned_workspace_inbound_mtls(
                    db, role, workspace, expected_target_id=target,
                )

        self.assertEqual(publish(),1)
        from apps.controlplane.go_versioned_scope_refresh import (
            _assert_connection,
            _mtls_scope_current,
            _owner_pin,
        )

        exact_manifest,identity=_owner_pin(target)
        self.assertEqual(exact_manifest,manifest)
        with (
            psycopg.connect(tls(ROLES[0]),autocommit=True) as outgoing,
            psycopg.connect(tls(publisher),autocommit=True) as incoming,
        ):
            _assert_connection(outgoing,identity)
            _assert_connection(incoming,identity)
            self.assertTrue(_mtls_scope_current(workspace,target,manifest,{
                "mtls_publisher":outgoing,"mtls_inbound_publisher":incoming,
            }))
            self.assertFalse(_mtls_scope_current(workspace,target,manifest,{
                "mtls_publisher":outgoing,
            }))
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT authority_kind,authority_id,authority_binding "
                "FROM hookstride_data.versioned_mtls_source_paid_authorities(%s,%s)",
                (project.pk, workspace),
            )
            rows = cursor.fetchall()
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0][0], "custom" if plan == "custom" else "paid_purchase")
            cursor.execute(
                "SELECT * FROM hookstride_data.versioned_mtls_source_paid_authorities(%s,%s)",
                (project.pk, uuid4()),
            )
            self.assertEqual(cursor.fetchall(), [])
        with (
            psycopg.connect(tls(reader), autocommit=True) as role,
            self.assertRaises(psycopg.errors.InsufficientPrivilege),
        ):
            role.execute(
                "SELECT * FROM hookstride_data.versioned_mtls_source_paid_authorities(%s,%s)",
                (project.pk, workspace),
            )
        # Ownership and transport are independent of the target owner. Test a
        # distinct actual source login with only exact function EXECUTE in Go.
        if plan == "team":
            metadata_role = sql.Identifier(SOURCE_METADATA_ROLE)
            source_owner = sql.Identifier(cfg["USER"])
            source_tables = ("webhooks_project", "destinations_inboundmtlscredential")
            with psycopg.connect(owner, autocommit=True) as admin:
                admin.execute(sql.SQL(
                    "CREATE ROLE {} LOGIN NOINHERIT PASSWORD 'synthetic-mtls-versioned'"
                ).format(metadata_role))
                admin.execute(sql.SQL("GRANT USAGE ON SCHEMA hookstride_data TO {}").format(
                    metadata_role,
                ))
                admin.execute(sql.SQL(
                    "GRANT EXECUTE ON FUNCTION "
                    "hookstride_data.versioned_mtls_source_paid_authorities(uuid,uuid),"
                    "hookstride_data.versioned_mtls_source_readiness_scope(uuid,uuid,uuid) TO {}"
                ).format(metadata_role))
                try:
                    for table in source_tables:
                        admin.execute(sql.SQL("ALTER TABLE public.{} OWNER TO {}").format(
                            sql.Identifier(table), metadata_role,
                        ))
                    with psycopg.connect(tls(SOURCE_METADATA_ROLE), autocommit=True) as source:
                        self.assertEqual(source.execute(
                            "SELECT ssl FROM pg_stat_ssl WHERE pid=pg_backend_pid()"
                        ).fetchone(), (True,))
                        self.assertEqual(source.execute(
                            "SELECT has_table_privilege(current_user,"
                            "'hookstride_data.event_plan_meter_lots','SELECT')"
                        ).fetchone(), (False,))
                        self.assertEqual(source.execute(
                            "SELECT * FROM hookstride_data.versioned_mtls_source_paid_authorities"
                            "(%s,%s)", (project.pk, workspace),
                        ).fetchall(), rows)
                        self.assertEqual(source.execute(
                            "SELECT * FROM hookstride_data.versioned_mtls_source_paid_authorities"
                            "(%s,%s)", (project.pk, uuid4()),
                        ).fetchall(), [])
                        self.assertEqual(len(source.execute(
                            "SELECT * FROM hookstride_data.versioned_mtls_source_readiness_scope"
                            "(%s,%s,%s)", (project.pk, workspace, project.django_admission_epoch),
                        ).fetchall()), 1)
                        with self.assertRaises(psycopg.errors.InsufficientPrivilege):
                            source.execute("SELECT * FROM hookstride_data.event_plan_meter_lots")
                    # A distinct source role cannot get the same witness over
                    # a non-TLS connection, even when credentials are valid.
                    with psycopg.connect(
                        make_conninfo(
                            host=cfg["HOST"],port=cfg["PORT"],dbname=cfg["NAME"],
                            user=SOURCE_METADATA_ROLE,password="synthetic-mtls-versioned",
                            sslmode="disable",
                        ), autocommit=True,
                    ) as source:
                        self.assertEqual(source.execute(
                            "SELECT * FROM hookstride_data.versioned_mtls_source_paid_authorities"
                            "(%s,%s)", (project.pk, workspace),
                        ).fetchall(), [])
                finally:
                    for table in source_tables:
                        admin.execute(sql.SQL("ALTER TABLE public.{} OWNER TO {}").format(
                            sql.Identifier(table), source_owner,
                        ))
        scoped = readiness_scope(project)
        self.assertIsNotNone(scoped)
        self.assertIn("authority_sha256", scoped[0])
        self.assertNotIn("allocation", scoped[0])
        with connection.cursor() as cursor:
            cursor.execute(
                """SELECT authority_kind,revoked_at IS NULL
                   FROM hookstride_data.versioned_mtls_inbound_binding
                   WHERE credential_id=%s AND project_id=%s AND workspace_id=%s AND target_id=%s""",
                (credential.pk,project.pk,workspace,target),
            )
            self.assertEqual(
                cursor.fetchone(), ("custom" if plan=="custom" else "paid_purchase",True),
            )
        with self.assertRaises(DatabaseError), transaction.atomic(), connection.cursor() as cursor:
            cursor.execute(
                "UPDATE hookstride_data.versioned_mtls_inbound_binding SET expires_at=expires_at "
                "WHERE credential_id=%s",(credential.pk,),
            )
        with tempfile.TemporaryDirectory(prefix="hookstride-client-mtls-") as private:
            root = Path(private)

            def save_pair(name, cert, secret):
                cert_path,key_path = root/f"{name}.crt",root/f"{name}.key"
                cert_path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
                key_path.write_bytes(secret.private_bytes(
                    serialization.Encoding.PEM,serialization.PrivateFormat.PKCS8,
                    serialization.NoEncryption(),
                ))
                key_path.chmod(0o600)
                return str(cert_path),str(key_path)

            ca_path=root/"client-ca.crt"
            ca_path.write_bytes(ca.public_bytes(serialization.Encoding.PEM))
            cert_path,key_path=save_pair("valid",certificate,key)
            wrong_cert_path,wrong_key_path=save_pair("wrong",wrong_cert,wrong_key)
            runner=os.environ["HOOKSTRIDE_VERSIONED_OUTBOUND_TEST_BINARY"]
            result=subprocess.run(
                [runner,"-test.run","^TestActualVersionedInboundMTLS$","-test.v"],
                env={
                    "PATH":os.defpath,"RUNNER_ENVIRONMENT":"github-hosted",
                    "HOOKSTRIDE_VERSIONED_MTLS_WRITER_DSN":tls(writer),
                    "HOOKSTRIDE_VERSIONED_MTLS_READER_DSN":tls(reader),
                    "HOOKSTRIDE_VERSIONED_MTLS_OWNER_DSN":owner,
                    "HOOKSTRIDE_VERSIONED_MTLS_PROJECT":str(project.pk),
                    "HOOKSTRIDE_VERSIONED_MTLS_DESTINATION":str(endpoint.pk),
                    "HOOKSTRIDE_VERSIONED_MTLS_SECOND_DESTINATION":str(second.pk),
                    "HOOKSTRIDE_VERSIONED_MTLS_CREDENTIAL":str(credential.pk),
                    "HOOKSTRIDE_VERSIONED_MTLS_CLIENT_TOKEN":token,
                    "HOOKSTRIDE_VERSIONED_MTLS_READINESS_SCOPE":json.dumps(scoped[0]),
                    "HOOKSTRIDE_VERSIONED_MTLS_CLIENT_CA":str(ca_path),
                    "HOOKSTRIDE_VERSIONED_MTLS_CLIENT_CERT":cert_path,
                    "HOOKSTRIDE_VERSIONED_MTLS_CLIENT_KEY":key_path,
                    "HOOKSTRIDE_VERSIONED_MTLS_WRONG_CERT":wrong_cert_path,
                    "HOOKSTRIDE_VERSIONED_MTLS_WRONG_KEY":wrong_key_path,
                },
                capture_output=True,text=True,timeout=50,check=False,
            )
        self.assertEqual(result.returncode,0,result.stdout[-3000:]+result.stderr[-1000:])
        self.assertIn("--- PASS: TestActualVersionedInboundMTLS",result.stdout)
        self._verify_mtls_runtime_fixture(result.stdout,scoped[0]["target"],scoped[0]["manifest"])
        credential.refresh_from_db()
        self.assertIsNotNone(credential.revoked_at)
        self.assertEqual(publish(),0)
        with connection.cursor() as cursor:
            if plan=="custom":
                cursor.execute(
                    "SELECT consumed FROM hookstride_data.custom_period_grants WHERE period_id=%s",
                    (paid_id,),
                )
            else:
                cursor.execute(
                    "SELECT consumed FROM hookstride_data.event_plan_meter_lots "
                    "WHERE purchase_id=%s",
                    (paid_id,),
                )
            self.assertEqual(cursor.fetchone(),(3,))
            cursor.execute(
                "SELECT revoked_at IS NOT NULL FROM hookstride_data.versioned_mtls_inbound_binding "
                "WHERE credential_id=%s",(credential.pk,),
            )
            self.assertEqual(cursor.fetchone(),(True,))
            cursor.execute("SELECT count(*) FROM hookstride_data.versioned_mtls_acceptance_marker")
            self.assertEqual(cursor.fetchone(),(0,))
            cursor.execute(
                "SELECT count(*) FROM hookstride_data.api_keys WHERE digest=%s",
                (bytes.fromhex(internal),),
            )
            self.assertEqual(cursor.fetchone(),(0,))

    def _verify_mtls_runtime_fixture(self, output, target, manifest):
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

        from apps.destinations.inbound_mtls_issuer import _b64
        from apps.destinations.inbound_mtls_readiness import (
            EDGE_DOMAIN,
            EDGE_HOST,
            EDGE_PORT,
            EDGE_VERSION,
            _canonical,
            verified_edge_lease,
        )
        from apps.destinations.models import VersionedMTLSRuntimeHealth
        from apps.destinations.versioned_mtls_runtime_health import (
            validate_runtime_receipt,
            verified_mtls_runtime_health,
        )

        lines=[row.split("MTLS_RUNTIME_RECEIPT_JSON:",1)[1] for row in output.splitlines()
               if "MTLS_RUNTIME_RECEIPT_JSON:" in row]
        self.assertEqual(len(lines),1)
        envelope=json.loads(lines[0])
        command=base64.b64decode(envelope["command"],validate=True)
        receipt=base64.b64decode(envelope["receipt"],validate=True)
        proof=base64.b64decode(envelope["proof"],validate=True)
        observed=json.loads(receipt)
        # The actual loopback client-cert HTTPS response and signed private
        # receipt use this same process key. The independent edge attestor
        # below is explicitly synthetic; no external host is contacted.
        now=int(timezone.now().timestamp())
        attestor=Ed25519PrivateKey.generate()
        edge=_canonical({
            "version":EDGE_VERSION,"host":EDGE_HOST,"port":EDGE_PORT,
            "instance":observed["instance"],"checked_at":now,"expires_at":now+90,
            "ordinary_origin_sha256":"a"*64,"direct_origin_denied":True,
        })
        with tempfile.TemporaryDirectory(prefix="hookstride-mtls-edge-proof-") as directory:
            root=Path(directory)
            (root/"attestor-verifier").write_text(
                _b64(attestor.public_key().public_bytes_raw()),encoding="ascii",
            )
            (root/"edge-attestation.json").write_text(json.dumps({
                "payload":_b64(edge),"signature":_b64(attestor.sign(EDGE_DOMAIN+edge)),
            }),encoding="ascii")
            with patch("apps.destinations.inbound_mtls_readiness.EDGE_DIRECTORY",root):
                actual=verified_edge_lease()
                start,expires=validate_runtime_receipt(
                    command=command,receipt=receipt,signature=proof,target_id=target,
                    manifest=manifest,edge=actual,now=now,
                )
                VersionedMTLSRuntimeHealth.objects.update_or_create(pk=1,defaults={
                    "target_id":target,"runtime_manifest_digest":manifest,"instance":actual["instance"],
                    "command":command,"receipt":receipt,"signature":proof,
                    "observed_at":start,"expires_at":expires,
                })
                self.assertTrue(verified_mtls_runtime_health(target,manifest))
                self.assertFalse(verified_mtls_runtime_health(uuid4(),manifest))
                VersionedMTLSRuntimeHealth.objects.filter(pk=1).update(
                    expires_at=expires+timedelta(hours=1),
                )
                self.assertFalse(verified_mtls_runtime_health(target,manifest))
                VersionedMTLSRuntimeHealth.objects.filter(pk=1).update(
                    expires_at=expires,signature=b"x"*64,
                )
                self.assertFalse(verified_mtls_runtime_health(target,manifest))
