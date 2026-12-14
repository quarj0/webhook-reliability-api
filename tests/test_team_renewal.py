import hashlib
from datetime import UTC, datetime, timedelta
from unittest.mock import patch
from uuid import uuid4

from cryptography.fernet import Fernet
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from apps.billing.go_escrow import reserve
from apps.billing.renewal import cancel_renewal, reserve_checkout, reserve_renewal, run_renewals
from apps.billing.views import _plan_catalog, _reconcile_verified_payment
from apps.controlplane.models import AccountMembership, BillingRecord, ProjectSubscription
from apps.projects.creation import create_project
from apps.webhooks.allowances import usage_snapshot
from apps.webhooks.models import Account, Project
from apps.webhooks.usage import consume_event_quota
from config.billing_catalog import catalog_defaults


@override_settings(
    PAYSTACK_SECRET_KEY="test-secret",
    PAYSTACK_RENEWAL_ENCRYPTION_KEY=Fernet.generate_key().decode(),
)
class TeamRenewalTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(
            username="renewal-owner", email="renewal@example.test",
        )
        account = Account.objects.create(name="Renewal", slug="renewal")
        AccountMembership.objects.create(account=account, user=self.user, role="owner")
        self.project = create_project(account_id=account.pk, name="Primary", slug="primary")
        self.sub = self.project.subscription
        self.plan = _plan_catalog()["team"]

    def checkout(self, auto_renew=False, reference="whr_test_renewal"):
        return reserve_checkout(
            self.project, self.user, reference=reference, plan_code="team",
            plan=self.plan, auto_renew=auto_renew,
        )

    def verify(self, record, reusable=True, channel="card", status="success"):
        payment = {
            "reference": record.external_id, "amount": record.amount_minor,
            "currency": record.currency, "status": status,
            "customer": {"email": self.user.email},
            "authorization": {
                "channel": channel, "reusable": reusable, "authorization_code": "AUTH_test",
            },
        }
        with patch("apps.billing.views._paystack", return_value=payment):
            return _reconcile_verified_payment(record.external_id)

    def expire(self):
        self.sub.refresh_from_db()
        self.sub.current_period_end = timezone.now() - timedelta(seconds=1)
        self.sub.save(update_fields=["current_period_end"])

    def test_legacy_consent_survives_expiry_task_before_renewal(self):
        from apps.billing.renewal import seal, unseal
        from apps.billing.tasks import expire_direct_billing_periods

        self.assertEqual(self.verify(self.checkout(True)), "succeeded")
        self.sub.refresh_from_db()
        metadata = dict(self.sub.metadata)
        consent = unseal(metadata["renewal_token"])
        consent.pop("monthly_event_quota")
        metadata.pop("team_purchased_quota")
        metadata["renewal_token"] = seal(consent)
        self.sub.metadata = metadata
        self.sub.save(update_fields=["metadata"])
        self.expire()
        self.assertEqual(expire_direct_billing_periods(), 1)
        self.assertEqual(expire_direct_billing_periods(), 0)
        self.sub.refresh_from_db()
        self.assertEqual(
            self.sub.metadata["team_purchased_quota"], self.plan["monthly_event_quota"],
        )
        self.assertIsNotNone(reserve_renewal(self.sub.pk))

    def test_reserved_team_terms_survive_catalog_edit(self):
        from django.conf import settings

        record = self.checkout(True)
        original = self.plan
        revised = {
            **settings.HOOKSTRIDE_DIRECT_PLANS,
            "team": {
                **settings.HOOKSTRIDE_DIRECT_PLANS["team"],
                "amount_minor": original["amount_minor"] + 100,
                "monthly_event_quota": original["monthly_event_quota"] + 10_000,
            },
        }
        with override_settings(HOOKSTRIDE_DIRECT_PLANS=revised):
            self.plan = _plan_catalog()["team"]
            with self.assertRaisesMessage(ValidationError, "Resolve the existing Team payment"):
                self.checkout(reference="whr_new_quota_before_old_settlement")
            self.assertEqual(self.verify(record), "succeeded")
            self.assertEqual(self.verify(record), "already")
            self.project.refresh_from_db()
            self.assertEqual(self.project.monthly_event_quota, original["monthly_event_quota"])
            self.expire()
            self.assertIsNone(reserve_renewal(self.sub.pk))

    def test_reserved_flex_terms_survive_same_price_quantity_change(self):
        from django.conf import settings

        original = _plan_catalog()["flex"]
        record = reserve_checkout(
            self.project, self.user, reference="whr_flex_old_offer",
            plan_code="flex", plan=original,
        )
        revised = {
            **settings.HOOKSTRIDE_DIRECT_PLANS,
            "flex": {
                **settings.HOOKSTRIDE_DIRECT_PLANS["flex"],
                "credits_per_purchase": original["credits_per_purchase"] + 10_000,
            },
        }
        with override_settings(HOOKSTRIDE_DIRECT_PLANS=revised):
            self.assertEqual(self.verify(record), "succeeded")
            self.assertEqual(self.verify(record), "already")
            self.sub.refresh_from_db()
            record.refresh_from_db()
            self.assertEqual(self.sub.metadata["flex_credits"], original["credits_per_purchase"])
            self.assertEqual(record.credits_granted, original["credits_per_purchase"])

    def test_same_price_changed_team_quota_requires_new_renewal_consent(self):
        from django.conf import settings

        self.assertEqual(self.verify(self.checkout(True)), "succeeded")
        self.expire()
        revised = {
            **settings.HOOKSTRIDE_DIRECT_PLANS,
            "team": {
                **settings.HOOKSTRIDE_DIRECT_PLANS["team"],
                "monthly_event_quota": self.plan["monthly_event_quota"] + 10_000,
            },
        }
        with override_settings(HOOKSTRIDE_DIRECT_PLANS=revised):
            self.assertIsNone(reserve_renewal(self.sub.pk))

    def test_reservation_pause_does_not_block_verified_payment(self):
        record = self.checkout(auto_renew=True)
        with override_settings(HOOKSTRIDE_BILLING_RESERVATIONS_PAUSED=True):
            with self.assertRaises(ValidationError):
                self.checkout(reference="whr_paused")
            self.assertEqual(self.verify(record), "succeeded")
            self.expire()
            self.assertIsNone(reserve_renewal(self.sub.pk))
        self.assertIsNotNone(reserve_renewal(self.sub.pk))

    @override_settings(HOOKSTRIDE_DIRECT_PLANS=catalog_defaults(revised=True)[1])
    def test_revised_quota_cannot_refill_an_existing_team_pass(self):
        from django.conf import settings

        old_catalog = {
            **settings.HOOKSTRIDE_DIRECT_PLANS,
            "team": {
                **settings.HOOKSTRIDE_DIRECT_PLANS["team"],
                "amount_minor": 9900, "monthly_event_quota": 100000,
            },
        }
        new_plan = _plan_catalog()["team"]
        with override_settings(HOOKSTRIDE_DIRECT_PLANS=old_catalog):
            self.plan = _plan_catalog()["team"]
            self.assertEqual(self.verify(self.checkout()), "succeeded")
        consume_event_quota(self.project, quantity=100000)
        self.plan = new_plan
        with self.assertRaises(ValidationError):
            self.checkout(reference="whr_revised_early")
        self.assertEqual(usage_snapshot(self.project)["events_remaining"], 0)
        self.expire()
        self.assertEqual(self.verify(self.checkout(reference="whr_revised_new")), "succeeded")
        self.assertEqual(
            usage_snapshot(self.project)["events_remaining"], new_plan["monthly_event_quota"],
        )

    @override_settings(HOOKSTRIDE_BILLING_RESERVATIONS_PAUSED=True)
    def test_cutover_pause_blocks_new_checkout_but_allows_existing_verification(self):
        with override_settings(HOOKSTRIDE_BILLING_RESERVATIONS_PAUSED=False):
            existing = self.checkout(True, reference="whr_before_cutover")
        with self.assertRaisesMessage(ValidationError, "temporarily unavailable"):
            self.checkout(reference="whr_during_cutover")
        self.assertEqual(self.verify(existing), "succeeded")
        self.expire()
        self.assertIsNone(reserve_renewal(self.sub.pk))
        self.assertEqual(BillingRecord.objects.count(), 1)

    @override_settings(HOOKSTRIDE_DIRECT_PLANS=catalog_defaults(revised=True)[1])
    def test_early_checkout_cannot_replace_existing_purchased_team_quota(self):
        self.plan = _plan_catalog()["team"]
        self.assertEqual(self.verify(self.checkout()), "succeeded")
        Project.objects.filter(pk=self.project.pk).update(monthly_event_quota=100_000)
        consume_event_quota(self.project, quantity=100_000)
        with self.assertRaisesMessage(ValidationError, "current pass ends"):
            self.checkout(reference="whr_early_revised_price")
        self.assertEqual(usage_snapshot(self.project)["events_remaining"], 0)
        self.expire()
        record = self.checkout(reference="whr_new_period")
        self.assertEqual(self.verify(record), "succeeded")
        self.assertEqual(
            usage_snapshot(self.project)["events_remaining"], self.plan["monthly_event_quota"],
        )

    def test_manual_checkout_does_not_enroll(self):
        self.assertEqual(self.verify(self.checkout()), "succeeded")
        self.sub.refresh_from_db()
        self.assertNotIn("renewal_token", self.sub.metadata)
        self.expire()
        self.assertIsNone(reserve_renewal(self.sub.pk))

    def test_opt_in_requires_reusable_card(self):
        self.assertEqual(self.verify(self.checkout(True), False, "mobile_money"), "succeeded")
        self.sub.refresh_from_db()
        self.assertNotIn("renewal_token", self.sub.metadata)

    def test_cancellation_prevents_late_checkout_enrollment(self):
        record = self.checkout(True)
        cancel_renewal(self.project)
        self.assertEqual(self.verify(record), "succeeded")
        self.sub.refresh_from_db()
        self.assertNotIn("renewal_token", self.sub.metadata)

    def test_reserved_once_and_cancel_does_not_create_another_charge(self):
        self.assertEqual(self.verify(self.checkout(True)), "succeeded")
        self.sub.refresh_from_db()
        self.assertIn("renewal_token", self.sub.metadata)
        self.assertNotIn("AUTH_test", str(self.sub.metadata))
        self.expire()
        payload = reserve_renewal(self.sub.pk)
        self.assertEqual(payload["authorization_code"], "AUTH_test")
        self.assertIsNone(reserve_renewal(self.sub.pk))
        with self.assertRaises(ValidationError):
            self.checkout(reference="whr_second_checkout")
        cancel_renewal(self.project)
        record = BillingRecord.objects.get(external_id=payload["reference"])
        self.assertEqual(self.verify(record), "succeeded")
        self.assertEqual(self.verify(record), "already")
        self.sub.refresh_from_db()
        self.assertNotIn("renewal_token", self.sub.metadata)
        self.assertEqual(
            usage_snapshot(self.project)["events_remaining"], self.plan["monthly_event_quota"],
        )

    def test_ambiguous_charge_is_only_verified_not_charged_again(self):
        self.assertEqual(self.verify(self.checkout(True)), "succeeded")
        self.expire()
        with patch("apps.billing.views._paystack", side_effect=ValueError) as provider:
            self.assertEqual(run_renewals(), 1)
            self.assertEqual(run_renewals(), 0)
        self.assertEqual(
            sum(call.args[0] == "/transaction/charge_authorization"
                for call in provider.call_args_list), 1,
        )

    def test_renewal_verification_rotates_past_uncertain_older_references(self):
        self.assertEqual(self.verify(self.checkout(True)), "succeeded")
        self.expire()
        payload = reserve_renewal(self.sub.pk)
        later = BillingRecord.objects.get(external_id=payload["reference"])
        other = Account.objects.create(name="Old renewal queue", slug="old-renewal-queue")
        project = Project.objects.create(account=other, name="Old", slug="old")
        sub = ProjectSubscription.objects.create(
            project=project, provider="direct", plan_code="team",
        )
        BillingRecord.objects.bulk_create([
            BillingRecord(
                subscription=sub, provider="direct", external_id=f"whr_renew_older_{i}",
                plan_code="team", amount_minor=later.amount_minor, currency=later.currency,
                occurred_at=later.occurred_at - timedelta(days=1), status="unverified",
            )
            for i in range(100)
        ])
        sub.billing_records.update(created_at=later.created_at - timedelta(days=1))
        payment = {
            "reference": later.external_id, "status": "success",
            "amount": later.amount_minor, "currency": later.currency,
        }

        def provider(path, **kwargs):
            self.assertTrue(path.startswith("/transaction/verify/"))
            if path.endswith(later.external_id):
                return payment
            raise ValueError("Unknown outcome")

        with patch("apps.billing.views._paystack", side_effect=provider) as verify:
            self.assertEqual(run_renewals(), 0)
            later.refresh_from_db()
            self.assertEqual(later.status, BillingRecord.Status.UNVERIFIED)
            self.assertEqual(verify.call_count, 100)
            # The first page remains unresolved, but the next reference is due.
            self.assertEqual(run_renewals(), 0)
            self.assertEqual(verify.call_count, 101)
        later.refresh_from_db()
        self.assertEqual(later.status, BillingRecord.Status.SUCCEEDED)
        self.sub.refresh_from_db()
        self.assertGreater(self.sub.current_period_end, timezone.now())
        self.assertEqual(sub.billing_records.filter(status="unverified").count(), 100)

    def test_blocked_older_subscriptions_do_not_starve_eligible_renewal(self):
        self.assertEqual(self.verify(self.checkout(True)), "succeeded")
        self.expire()
        self.sub.refresh_from_db()
        older = self.sub.current_period_end - timedelta(days=1)
        # More than one page of permanently ineligible and uncertain rows, plus
        # a full page of active rows with an already-reserved renewal reference.
        projects = Project.objects.bulk_create([
            Project(
                account=self.project.account, name=f"Older {i}", slug=f"older-{i}",
                monthly_event_quota=self.plan["monthly_event_quota"], is_active=i >= 101,
            )
            for i in range(303)
        ])
        subscriptions = ProjectSubscription.objects.bulk_create([
            ProjectSubscription(
                project=project, provider="direct", plan_code="team",
                status="active", current_period_end=older, metadata=self.sub.metadata,
            )
            for project in projects
        ])
        records = []
        for i, sub in enumerate(subscriptions[101:], start=101):
            existing = i >= 202
            reference = (
                "whr_renew_" + hashlib.sha256(
                    f"{sub.pk}:{older.isoformat()}".encode()
                ).hexdigest()[:40]
                if existing else f"whr_uncertain_{i}"
            )
            records.append(BillingRecord(
                subscription=sub, provider="direct", external_id=reference,
                plan_code="team", amount_minor=self.plan["amount_minor"],
                currency=self.plan["currency"], occurred_at=older,
                status="succeeded" if existing else "unverified",
            ))
        BillingRecord.objects.bulk_create(records)

        with patch("apps.billing.views._paystack", side_effect=ValueError) as provider:
            self.assertEqual(run_renewals(), 1)
            self.assertEqual(run_renewals(), 0)

        charges = [
            call.kwargs["payload"] for call in provider.call_args_list
            if call.args[0] == "/transaction/charge_authorization"
        ]
        self.assertEqual(len(charges), 1)
        record = BillingRecord.objects.get(external_id=charges[0]["reference"])
        self.assertEqual(record.subscription_id, self.sub.pk)
        self.assertEqual(record.status, BillingRecord.Status.UNVERIFIED)

    def test_failed_renewal_disables_future_automatic_attempts(self):
        self.assertEqual(self.verify(self.checkout(True)), "succeeded")
        self.expire()
        payload = reserve_renewal(self.sub.pk)
        record = BillingRecord.objects.get(external_id=payload["reference"])
        self.assertEqual(self.verify(record, status="failed"), "failed")
        self.sub.refresh_from_db()
        self.assertNotIn("renewal_token", self.sub.metadata)
        self.assertIsNone(reserve_renewal(self.sub.pk))

    def test_legacy_pending_charge_and_early_extension_keep_calendar_reset(self):
        start = datetime(2026, 11, 29, tzinfo=UTC)
        with patch("django.utils.timezone.now", return_value=start):
            record = self.checkout()
            record.team_allowance_window = "calendar_month"
            record.save(update_fields=["team_allowance_window"])
            self.assertEqual(self.verify(record), "succeeded")
            consume_event_quota(self.project, quantity=self.plan["monthly_event_quota"])
            self.assertEqual(usage_snapshot(self.project)["events_remaining"], 0)
            extension = self.checkout(reference="whr_legacy_extension")
            self.assertEqual(extension.team_allowance_window, "calendar_month")
            self.assertEqual(self.verify(extension), "succeeded")
            self.assertEqual(usage_snapshot(self.project)["events_remaining"], 0)
        with patch("django.utils.timezone.now", return_value=start + timedelta(days=2)):
            self.assertEqual(usage_snapshot(self.project)["allowance_window"], "calendar_month")
            self.assertEqual(
                usage_snapshot(self.project)["events_remaining"], self.plan["monthly_event_quota"],
            )
            self.sub.refresh_from_db()
            self.assertNotIn("team_period_start", self.sub.metadata)

    def test_older_legacy_payment_settling_late_preserves_both_windows(self):
        start = datetime(2026, 11, 29, tzinfo=UTC)
        with patch("django.utils.timezone.now", return_value=start):
            old = self.checkout(reference="whr_legacy_pending")
            old.team_allowance_window = "calendar_month"
            old.save(update_fields=["team_allowance_window"])
            newer = self.checkout(reference="whr_newer_prepaid")
            self.assertEqual(self.verify(newer), "succeeded")
            self.sub.refresh_from_db()
            end = self.sub.current_period_end
            consume_event_quota(self.project, quantity=self.plan["monthly_event_quota"])
            self.assertEqual(self.verify(old), "succeeded")
            self.assertEqual(usage_snapshot(self.project)["events_remaining"], 0)
        with patch("django.utils.timezone.now", return_value=start + timedelta(days=2)):
            self.assertEqual(usage_snapshot(self.project)["allowance_window"], "prepaid_period")
            self.assertEqual(usage_snapshot(self.project)["events_remaining"], 0)
        with patch("django.utils.timezone.now", return_value=end):
            self.assertEqual(usage_snapshot(self.project)["allowance_window"], "calendar_month")
            self.assertEqual(
                usage_snapshot(self.project)["events_remaining"], self.plan["monthly_event_quota"],
            )
            consume_event_quota(self.project, quantity=self.plan["monthly_event_quota"])
        with patch("django.utils.timezone.now", return_value=end + timedelta(days=5)):
            self.assertEqual(
                usage_snapshot(self.project)["events_remaining"], self.plan["monthly_event_quota"],
            )

    def test_early_verified_renewal_does_not_refill_current_period(self):
        self.assertEqual(self.verify(self.checkout()), "succeeded")
        consume_event_quota(self.project, quantity=3)
        self.assertEqual(
            usage_snapshot(self.project)["events_remaining"], self.plan["monthly_event_quota"] - 3,
        )
        self.sub.refresh_from_db()
        old_end = self.sub.current_period_end
        self.assertEqual(self.verify(self.checkout(reference="whr_second")), "succeeded")
        self.sub.refresh_from_db()
        self.assertEqual(self.sub.current_period_end, old_end + timedelta(days=30))
        self.assertEqual(
            usage_snapshot(self.project)["events_remaining"], self.plan["monthly_event_quota"] - 3,
        )

    def test_verified_renewal_preserves_current_escrow_and_starts_fresh_at_boundary(self):
        now = datetime(2026, 11, 15, tzinfo=UTC)
        with patch("django.utils.timezone.now", return_value=now):
            self.assertEqual(self.verify(self.checkout()), "succeeded")
            self.sub.refresh_from_db()
            period_end = self.sub.current_period_end
            reserve(
                allocation_id=uuid4(), workspace_id=self.project.account_id,
                subscription_id=self.sub.pk, units=90000, expires_at=now + timedelta(days=2),
            )
            consume_event_quota(self.project, quantity=3)
            self.assertEqual(
                self.verify(self.checkout(reference="whr_escrow_renewal")), "succeeded",
            )
            self.assertEqual(
                usage_snapshot(self.project)["events_remaining"],
                self.plan["monthly_event_quota"] - 90003,
            )
        with patch("django.utils.timezone.now", return_value=period_end):
            self.assertEqual(
                usage_snapshot(self.project)["events_remaining"], self.plan["monthly_event_quota"],
            )

    def test_sandbox_expiry_requires_test_credentials_and_confirmation(self):
        self.assertEqual(self.verify(self.checkout(True)), "succeeded")
        self.sub.refresh_from_db()
        end = self.sub.current_period_end
        with self.assertRaises(CommandError):
            call_command("simulate_team_renewal", project=self.project.pk, confirm=True)
        with (
            override_settings(HOOKSTRIDE_RENEWAL_SANDBOX=True, PAYSTACK_SECRET_KEY="sk_live_fake"),
            self.assertRaises(CommandError),
        ):
            call_command("simulate_team_renewal", project=self.project.pk, confirm=True)
        with override_settings(HOOKSTRIDE_RENEWAL_SANDBOX=True, PAYSTACK_SECRET_KEY="sk_test_fake"):
            call_command("simulate_team_renewal", project=self.project.pk)
            self.sub.refresh_from_db()
            self.assertEqual(self.sub.current_period_end, end)
            call_command("simulate_team_renewal", project=self.project.pk, confirm=True)
            self.sub.refresh_from_db()
            self.assertLessEqual(self.sub.current_period_end, timezone.now())
            self.assertIsNotNone(reserve_renewal(self.sub.pk))

    def test_failed_enrollment_clears_pending_consent(self):
        record = self.checkout(True)
        self.assertEqual(self.verify(record, status="failed"), "failed")
        self.sub.refresh_from_db()
        self.assertNotIn("renewal_reference", self.sub.metadata)
        self.assertNotIn("renewal_consent", self.sub.metadata)
