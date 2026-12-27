"""Actual source purchase scope and certificate binding, no live role or TLS listener."""

import base64
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from django.db import DatabaseError, connection, transaction
from django.utils import timezone

from apps.billing.event_plan_runtime import activate_paid_event_plan
from apps.destinations.models import EndpointMTLSCredential
from apps.destinations.mtls_credentials import (
    decrypt_client_identity,
    encrypt_client_identity,
    receiver_url_digest,
    validate_client_identity,
)
from apps.destinations.mtls_entitlement import (
    VersionedPaidMTLSAuthority,
    binding_fields,
    mtls_authorities,
    mtls_contract,
)
from apps.webhooks.models import Endpoint
from tests import test_event_plan_meter_foundation as fixture
from tests.test_destination_mtls_preparation import identity

ROOT = Path(__file__).resolve().parents[1]


class VersionedPaidMTLSBindingTests(fixture.EventPlanMeterFoundationTests):
    def _install_exact_target(self):
        # The inherited fixture already installed event_plan_meter and
        # event_plan_financial_reconciliation. Add the reviewed siblings
        # before activation, never on an existing live schema.
        with connection.cursor() as cursor:
            for filename in (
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
                "custom_billing_router_witness.sql",
                "versioned_billing_router.sql",
            ):
                cursor.execute((ROOT / "dataplane" / filename).read_text())

    def _prove_paid_binding(self, plan, units):
        self._install_exact_target()
        purchase = self.make_purchase(plan, units)
        project = self.project
        self.assertIsNone(mtls_contract(project))
        with patch("apps.billing.event_plan_runtime.activation_runtime_ready", return_value=True):
            purchase = activate_paid_event_plan(
                workspace_id=project.account_id, purchase_id=purchase.pk, target_id=self.target,
            )
        project.refresh_from_db()
        authorities = mtls_authorities(project)
        self.assertEqual(len(authorities), 1)
        grant = authorities[0]
        self.assertIsInstance(grant, VersionedPaidMTLSAuthority)
        self.assertEqual((grant.purchase_id, grant.activation_digest), (
            purchase.pk, purchase.activation_digest,
        ))
        if plan == "team":
            self.assertEqual(grant.valid_until, purchase.period_ends_at)
        else:
            self.assertGreater(grant.valid_until, timezone.now() + timedelta(days=365))
        endpoint = Endpoint.objects.create(
            project=project, name="Paid versioned leaf", url="https://receiver.example/receive",
        )
        material = identity()
        fingerprint = validate_client_identity(**material, now=timezone.now())
        generation = uuid4()
        binding = binding_fields(grant)
        self.assertIsNone(binding["enterprise_contract_id"])
        self.assertIsNone(binding["paid_subscription_id"])
        with self.settings(
            WEBHOOK_INGRESS_ENCRYPTION_KEY=base64.urlsafe_b64encode(b"m" * 32).decode(),
        ):
            cred = EndpointMTLSCredential.objects.create(
                endpoint=endpoint,
                generation=generation,
                required_at=timezone.now(),
                certificate_fingerprint=fingerprint.fingerprint,
                receiver_url_digest=receiver_url_digest(endpoint.url),
                valid_from=fingerprint.valid_from,
                valid_until=fingerprint.valid_until,
                credential_ciphertext=encrypt_client_identity(
                    endpoint, generation, **material, **binding,
                ),
                **binding,
            )
            self.assertEqual(decrypt_client_identity(endpoint, cred), material)
            self.assertEqual(mtls_contract(project, credential=cred), grant)
            cred.versioned_activation_digest = "a" * 64
            with self.assertRaises(ValueError):
                decrypt_client_identity(endpoint, cred)
            with self.assertRaises(DatabaseError), transaction.atomic():
                cred.save(update_fields=["versioned_activation_digest"])
        cred.refresh_from_db()
        with connection.cursor() as cursor:
            cursor.execute(
                "UPDATE hookstride_data.event_plan_meter_lots SET authority_until="
                "clock_timestamp()+interval '2 seconds' WHERE purchase_id=%s",
                (purchase.pk,),
            )
            cursor.execute("SELECT pg_sleep(2.1)")
        self.assertEqual(mtls_authorities(project), ())
        self.assertIsNone(mtls_contract(project, credential=cred))

    def test_versioned_paid_flex_exact_purchase_and_aad(self):
        self._prove_paid_binding("flex", 25_000)

    def test_versioned_paid_team_exact_purchase_and_aad(self):
        self._prove_paid_binding("team", 250_000)
