"""Real Support approval flows: same tenant/role controls, no billing or key writes."""

import base64
from datetime import timedelta
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.utils import timezone

from apps.alerts.models import FailureAlertPreference, FailureAlertRateWindow
from apps.controlplane.models import AccountMembership, ControlToken, ProjectSubscription, UserMFA
from apps.ingress.models import EndpointDeliveryContract, IncomingSource, ReferenceBinding
from apps.support.billing_context import usage_snapshot
from apps.support.models import SupportActionApproval
from apps.webhooks.models import Account, Endpoint, Event, Project, UsageMonthly
from apps.webhooks.usage import current_period_start


@override_settings(
    SUPPORT_AI_API_KEY="test-key",
    WEBHOOK_INGRESS_ENABLED=True,
    WEBHOOK_INGRESS_ENCRYPTION_KEY=base64.urlsafe_b64encode(b"x" * 32).decode(),
)
class SupportUserActionTests(TestCase):
    def setUp(self):
        cache.clear()
        self.user = get_user_model().objects.create_user(
            username="owner@example.test", email="owner@example.test"
        )
        UserMFA.objects.create(
            user=self.user, encrypted_secret="test-only", confirmed_at=timezone.now()
        )
        self.account = Account.objects.create(name="Team", slug="action-team")
        self.member = AccountMembership.objects.create(
            user=self.user, account=self.account, role="owner"
        )
        self.project = Project.objects.create(
            account=self.account, name="Project", slug="project", monthly_event_quota=1000
        )
        self.sub = ProjectSubscription.objects.create(
            project=self.project, provider="direct", plan_code="free", status="active"
        )
        self.endpoint = Endpoint.objects.create(
            project=self.project, name="Receiver", url="https://receiver.example.test/hook"
        )
        _, self.token = ControlToken.issue(
            user=self.user,
            name="test",
            expires_at=timezone.now() + timedelta(hours=1),
            mfa_verified=True,
        )

    def post(self, stage, body):
        return self.client.post(
            "/control/v1/support/project-actions/" + stage + "/",
            body,
            content_type="application/json",
            HTTP_AUTHORIZATION="Bearer " + self.token,
        )

    def body(self, action, payload, project=True):
        return {
            "project_id": str(self.project.pk) if project else None,
            "action": action,
            "payload": payload,
        }

    def approve(self, body):
        preview = self.post("preview", body)
        self.assertEqual(preview.status_code, 200, preview.data)
        return {**body, "approval_id": preview.data["approval_id"]}

    def test_preview_is_read_only_and_test_event_uses_stored_credentials_once(self):
        body = self.body("event.test", {"destination_id": str(self.endpoint.pk)})
        approved = self.approve(body)
        self.assertFalse(Event.objects.exists())
        self.assertFalse(UsageMonthly.objects.exists())
        with patch("apps.support.user_actions.deliver_event.delay") as enqueue:
            with self.captureOnCommitCallbacks(execute=True):
                result = self.post("confirm", approved)
            self.assertEqual(result.status_code, 200, result.data)
            enqueue.assert_called_once()
        event = Event.objects.get()
        self.assertEqual(event.endpoint_id, self.endpoint.pk)
        self.assertEqual(event.payload["source"], "support")
        self.assertEqual(UsageMonthly.objects.get().events_ingested, 1)
        self.assertEqual(self.post("confirm", approved).status_code, 400)
        self.assertEqual(Event.objects.count(), 1)
        self.assertNotIn("signing_secret", str(result.data))

    def test_replay_uses_existing_handler_and_charges_only_confirmation(self):
        original = Event.objects.create(
            endpoint=self.endpoint, event_type="paid", payload={"order": 1}, status="delivered"
        )
        approved = self.approve(self.body("event.replay", {"event_id": str(original.pk)}))
        with patch("apps.events.api_views.deliver_event.delay"):
            response = self.post("confirm", approved)
        self.assertEqual(response.status_code, 200, response.data)
        replay = Event.objects.get(replayed_from=original)
        self.assertEqual(replay.payload, original.payload)
        self.assertEqual(UsageMonthly.objects.get().events_ingested, 1)

    def test_stale_and_revoked_permissions_cannot_confirm(self):
        approved = self.approve(self.body("event.test", {"destination_id": str(self.endpoint.pk)}))
        self.member.role = "viewer"
        self.member.save(update_fields=["role"])
        self.assertEqual(self.post("confirm", approved).status_code, 403)
        self.assertFalse(Event.objects.exists())
        self.assertIsNone(SupportActionApproval.objects.get().confirmed_at)

    def test_cross_tenant_resource_and_tampering_are_rejected(self):
        other = Project.objects.create(account=self.account, name="Other", slug="other")
        dest = Endpoint.objects.create(
            project=other, name="Other", url="https://receiver.example.test/"
        )
        self.assertEqual(
            self.post(
                "preview", self.body("event.test", {"destination_id": str(dest.pk)})
            ).status_code,
            404,
        )
        approved = self.approve(self.body("event.test", {"destination_id": str(self.endpoint.pk)}))
        approved["payload"]["destination_id"] = str(dest.pk)
        self.assertEqual(self.post("confirm", approved).status_code, 400)

    @override_settings(WEBHOOK_INGRESS_ENABLED=False)
    def test_outgoing_actions_work_without_incoming_gateway(self):
        with patch("apps.webhooks.serializers.validate_public_webhook_url"):
            approved = self.approve(
                self.body(
                    "destination.create",
                    {"name": "New", "url": "https://receiver.example.test/new"},
                )
            )
            self.assertEqual(self.post("confirm", approved).status_code, 200)
        approved = self.approve(self.body("event.test", {"destination_id": str(self.endpoint.pk)}))
        self.assertEqual(self.post("confirm", approved).status_code, 200)
        self.assertEqual(
            self.post(
                "preview",
                self.body(
                    "source.create", {"name": "No", "provider": "custom", "routing": "rules"}
                ),
            ).status_code,
            404,
        )

    def test_first_project_creation_scopes_workspace_and_requires_admin(self):
        body = self.body(
            "project.create",
            {
                "account_id": str(self.account.pk),
                "name": "First via Support",
                "slug": "first-support",
            },
            False,
        )
        self.assertEqual(self.post("preview", body).status_code, 403)
        self.project.is_active = False
        self.project.save(update_fields=["is_active"])
        approved = self.approve(body)
        self.assertEqual(self.post("confirm", approved).status_code, 200)
        created = Project.objects.get(slug="first-support")
        self.assertEqual(created.account_id, self.account.pk)
        self.assertEqual(created.subscription.plan_code, "free")
        self.assertEqual(self.post("confirm", approved).status_code, 400)
        foreign = Account.objects.create(name="Foreign", slug="foreign")
        body["payload"]["account_id"] = str(foreign.pk)
        self.assertEqual(self.post("preview", body).status_code, 404)

    def test_project_slug_change_preserves_tenant_and_rejects_stale_preview(self):
        payload = {
            "name": "Updated",
            "slug": "updated",
            "expected_name": self.project.name,
            "expected_slug": self.project.slug,
        }
        approved = self.approve(self.body("project.configure", payload))
        self.project.name = "Someone changed it"
        self.project.save(update_fields=["name"])
        self.assertEqual(self.post("confirm", approved).status_code, 400)
        self.project.refresh_from_db()
        self.assertEqual(self.project.slug, "project")

    def test_binding_and_delivery_format_preserve_existing_authentication(self):
        self.sub.plan_code = "team"
        self.sub.save(update_fields=["plan_code"])
        source = IncomingSource.objects.create(
            project=self.project,
            name="Ref",
            provider="custom",
            routing="reference",
            signing_secret="test-only",
        )
        approved = self.approve(
            self.body(
                "binding.create",
                {
                    "source": str(source.pk),
                    "endpoint": str(self.endpoint.pk),
                    "reference": "order-1",
                },
            )
        )
        self.assertEqual(self.post("confirm", approved).status_code, 200)
        self.assertEqual(ReferenceBinding.objects.get().endpoint_id, self.endpoint.pk)
        contract = EndpointDeliveryContract.objects.create(
            endpoint=self.endpoint, payload_format="envelope", auth_mode="signed"
        )
        payload = {
            "destination_id": str(self.endpoint.pk),
            "payload_format": "mapped",
            "field_map": {"type": "event.type"},
            "expected_payload_format": "envelope",
            "expected_field_map": {},
        }
        approved = self.approve(self.body("destination.delivery", payload))
        self.assertEqual(self.post("confirm", approved).status_code, 200)
        contract.refresh_from_db()
        self.assertEqual(contract.auth_mode, "signed")
        self.assertEqual(contract.field_map, {"type": "event.type"})
        payload["credential"] = "forbidden"
        self.assertEqual(
            self.post("preview", self.body("destination.delivery", payload)).status_code, 400
        )

    def test_member_change_uses_owner_boundary_and_rechecks_stale_role(self):
        user = get_user_model().objects.create_user(
            username="member@example.test", email="member@example.test"
        )
        member = AccountMembership.objects.create(user=user, account=self.account, role="viewer")
        body = self.body(
            "team.member",
            {
                "member_id": str(member.pk),
                "action": "role",
                "role": "developer",
                "expected_role": "viewer",
            },
        )
        approved = self.approve(body)
        self.assertEqual(self.post("confirm", approved).status_code, 200)
        member.refresh_from_db()
        self.assertEqual(member.role, "developer")
        self.assertEqual(self.post("preview", body).status_code, 400)
        owner = self.body(
            "team.member",
            {"member_id": str(self.member.pk), "action": "remove", "expected_role": "owner"},
        )
        self.assertEqual(self.post("preview", owner).status_code, 403)

    def test_billing_key_and_security_actions_are_not_executable(self):
        for action in [
            "billing.checkout",
            "billing.verify",
            "billing.cancel",
            "billing.upgrade",
            "api_key.create",
            "api_key.reveal",
            "api_key.rotate",
            "secret.rotate",
            "mfa.disable",
            "team.transfer_owner",
        ]:
            with self.subTest(action=action):
                self.assertEqual(self.post("preview", self.body(action, {})).status_code, 400)
        self.sub.refresh_from_db()
        self.assertEqual(self.sub.plan_code, "free")

    def test_usage_facts_distinguish_expired_team_and_flex_balance(self):
        self.sub.plan_code = "team"
        self.sub.current_period_end = timezone.now() - timedelta(seconds=1)
        self.sub.save()
        self.project.monthly_event_quota = 100000
        self.project.save()
        UsageMonthly.objects.create(
            project=self.project, period_start=current_period_start(), events_ingested=42
        )
        with override_settings(CONTROL_DEFAULT_EVENT_QUOTA=1000):
            facts = usage_snapshot(self.project)
        self.assertEqual(facts["events_remaining"], 958)
        self.assertEqual(facts["effective_plan"], "free")
        self.sub.plan_code = "flex"
        self.sub.metadata = {"flex_credits": 23}
        self.sub.save()
        self.assertEqual(usage_snapshot(self.project)["flex_credits_remaining"], 23)
        self.sub.status = "cancelled"
        self.sub.save()
        self.assertEqual(usage_snapshot(self.project)["flex_credits_remaining"], 0)

    @patch("apps.support.api.stream_answer")
    def test_chat_returns_verified_remaining_allowance_without_model(self, model):
        UsageMonthly.objects.create(
            project=self.project, period_start=current_period_start(), events_ingested=42
        )
        for question in (
            "How many event units are left in my plan?",
            "How many event units remain?",
            "How many events remain?",
            "How many units remain?",
            "Show remaining event units.",
            "What is my event-unit balance?",
            "What remains of my plan?",
        ):
            with self.subTest(question=question):
                model.reset_mock()
                result = self.client.post(
                    "/control/v1/support/ai/",
                    {"message": question, "project_id": str(self.project.pk)},
                    content_type="application/json",
                    HTTP_AUTHORIZATION="Bearer " + self.token,
                )
                self.assertEqual(result.status_code, 200)
                answer = b"".join(result.streaming_content).decode()
                self.assertIn("958", answer)
                self.assertIn("42", answer)
                model.assert_not_called()
        self.assertEqual(UsageMonthly.objects.get().events_ingested, 42)

    @patch("apps.support.api.stream_answer")
    def test_remaining_units_without_selected_project_requests_scope_without_model(self, model):
        result = self.client.post(
            "/control/v1/support/ai/",
            {"message": "How many event units remain?"},
            content_type="application/json",
            HTTP_AUTHORIZATION="Bearer " + self.token,
        )
        self.assertEqual(result.status_code, 200)
        answer = b"".join(result.streaming_content).decode()
        self.assertIn("Choose a project you can access", answer)
        self.assertIn("select_project", answer)
        model.assert_not_called()
        self.assertFalse(UsageMonthly.objects.exists())

    def test_testing_balance_never_reads_production_allowance(self):
        from apps.support.billing_context import verified_read_reply
        from apps.webhooks.models import Project

        self.project.environment = Project.Environment.TESTING
        with patch("apps.support.billing_context.usage_snapshot") as snapshot:
            answer, action = verified_read_reply(
                "How many event units remain?", self.project, self.user,
            )
            snapshot.assert_not_called()
        self.assertIn("Testing uses separate accounting", answer)
        self.assertIsNone(action)

    def test_verified_balance_distinguishes_paid_period_from_calendar_count(self):
        from apps.support.billing_context import verified_read_reply

        with patch("apps.support.billing_context.usage_snapshot", return_value={
            "effective_plan": "team",
            "allowance_type": "monthly",
            "allowance_window": "prepaid_period",
            "events_remaining": 950,
            "event_quota": 1000,
            "events_accepted": 42,
        }):
            answer, action = verified_read_reply(
                "How many event units remain?", self.project, self.user,
            )
        self.assertIn("950", answer)
        self.assertIn("applicable prepaid period", answer)
        self.assertIn("42", answer)
        self.assertIn("not delivered-event totals or credit balances", answer)
        self.assertEqual(action, "project_actions")

    def test_event_metering_question_is_not_answered_as_personal_balance(self):
        from apps.support.billing_context import verified_read_reply

        self.assertIsNone(verified_read_reply(
            "How many event units does each retry use?", self.project, self.user
        ))

    def test_invitation_preview_does_not_send_and_confirm_uses_existing_service(self):
        import uuid
        from types import SimpleNamespace

        body = self.body("team.invite", {"email": "new@example.test", "role": "developer"})
        self.assertEqual(self.post("preview", body).status_code, 403)
        self.sub.plan_code = "team"
        self.sub.save(update_fields=["plan_code"])
        invitation = SimpleNamespace(
            pk=uuid.uuid4(), expires_at=timezone.now() + timedelta(days=7),
        )
        with patch(
            "apps.workspaces.api_views.send_invitation", return_value=invitation,
        ) as send:
            approved = self.approve(body)
            send.assert_not_called()
            response = self.post("confirm", approved)
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response["Cache-Control"], "private, no-store")
            self.assertEqual(response.data, {
                "success": True,
                "result": {
                    "id": str(invitation.pk),
                    "workspace_id": str(self.account.pk),
                    "expires_at": invitation.expires_at,
                    "sent": True,
                    "email_dispatch": "provider_accepted",
                },
            })
            send.assert_called_once()
            self.assertEqual(send.call_args.kwargs["account"], self.account)
            self.assertEqual(send.call_args.kwargs["invited_by"], self.user)
        self.member.role = "admin"
        self.member.save(update_fields=["role"])
        body["payload"]["role"] = "admin"
        self.assertEqual(self.post("preview", body).status_code, 403)

    @override_settings(RESEND_API_KEY="fixture-only", AUTH_EMAIL_FROM="noreply@example.test")
    def test_alert_preferences_and_test_use_owner_policy_and_queue_once(self):
        approved = self.approve(
            self.body("alerts.update", {"enabled": True, "expected_enabled": False})
        )
        self.assertFalse(FailureAlertPreference.objects.exists())
        self.assertEqual(self.post("confirm", approved).status_code, 200)
        self.assertTrue(FailureAlertPreference.objects.get().enabled)
        approved = self.approve(self.body("alerts.test", {}))
        with patch("apps.alerts.api.send_test_failure_alert.delay") as send:
            with self.captureOnCommitCallbacks(execute=True):
                response = self.post("confirm", approved)
            self.assertEqual(response.status_code, 200, response.data)
            counter = FailureAlertRateWindow.objects.get(project=self.project)
            send.assert_called_once_with(str(self.project.pk), str(self.user.pk), counter.pk)
        self.member.role = "admin"
        self.member.save(update_fields=["role"])
        self.assertEqual(
            self.post(
                "preview", self.body("alerts.update", {"enabled": False, "expected_enabled": True})
            ).status_code,
            403,
        )

    def test_snapshot_capabilities_are_role_scoped_and_never_return_secret_values(self):
        path = "/control/v1/support/project-actions/?project_id=" + str(self.project.pk)
        result = self.client.get(path, HTTP_AUTHORIZATION="Bearer " + self.token)
        self.assertEqual(result.status_code, 200, result.data)
        self.assertIn("event.test", result.data["available_actions"])
        self.assertIn("team.member", result.data["available_actions"])
        self.assertEqual(result.data["usage"]["events_remaining"], 1000)
        self.assertNotIn("signing_secret", str(result.data))
        self.member.role = "viewer"
        self.member.save(update_fields=["role"])
        result = self.client.get(path, HTTP_AUTHORIZATION="Bearer " + self.token)
        self.assertEqual(result.data["available_actions"], [])
        self.assertIsNone(result.data["billing"])
        self.assertIsNone(result.data["team"])
        self.assertIsNone(result.data["alerts"])
        self.assertEqual(result.data["usage"]["events_remaining"], 1000)

    def test_exhausted_quota_does_not_use_approval_or_create_event(self):
        self.project.monthly_event_quota = 0
        self.project.save(update_fields=["monthly_event_quota"])
        approved = self.approve(self.body("event.test", {"destination_id": str(self.endpoint.pk)}))
        self.assertEqual(self.post("confirm", approved).status_code, 429)
        self.assertFalse(Event.objects.exists())
        self.assertIsNone(SupportActionApproval.objects.get().confirmed_at)

    def test_privileged_support_actions_do_not_bypass_mfa(self):
        _, token = ControlToken.issue(
            user=self.user, name="unverified", expires_at=timezone.now() + timedelta(hours=1)
        )
        response = self.client.post(
            "/control/v1/support/project-actions/preview/",
            self.body("team.invite", {"email": "no@example.test", "role": "viewer"}),
            content_type="application/json",
            HTTP_AUTHORIZATION="Bearer " + token,
        )
        self.assertEqual(response.status_code, 401)
        self.assertFalse(SupportActionApproval.objects.exists())
