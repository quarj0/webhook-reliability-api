from datetime import timedelta
from unittest.mock import patch
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from apps.controlplane.go_inbound_sync import seal_managed_source_projection
from apps.controlplane.models import AccountMembership, ControlToken
from apps.ingress.models import EventRoute, IncomingSource
from apps.ingress.source_lifecycle import _locked_source
from apps.webhooks.models import Account, Endpoint, Project


@override_settings(
    WEBHOOK_INGRESS_ENABLED=True,
    WEBHOOK_INGRESS_ENCRYPTION_KEY="YWFhYWFhYWFhYWFhYWFhYWFhYWFhYWFhYWFhYWFhYWE=",
)
class SourceLifecycleTests(TestCase):
    def setUp(self):
        user = get_user_model().objects.create_user(
            username="lifecycle@example.test", email="lifecycle@example.test",
        )
        account = Account.objects.create(name="Lifecycle", slug="lifecycle")
        self.member = AccountMembership.objects.create(
            account=account, user=user, role=AccountMembership.Role.DEVELOPER,
        )
        self.project = Project.objects.create(account=account, name="Sources", slug="sources")
        other = Account.objects.create(name="Other", slug="lifecycle-other")
        self.other = Project.objects.create(account=other, name="Other", slug="other")
        self.source = self.create_source(self.project)
        self.client = APIClient()
        self.token, token = ControlToken.issue(
            user=user, name="Dashboard session", expires_at=timezone.now() + timedelta(hours=1),
        )
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {token}")

    def create_source(self, project, **extra):
        return IncomingSource.objects.create(
            project=project, name="Source", provider="custom",
            signing_secret="fixture-only-secret-12345678901234", **extra,
        )

    def path(self, source, project=None):
        project = project or self.project
        return f"/control/v2/projects/{project.pk}/incoming/sources/{source.pk}/lifecycle/"

    def test_legacy_pause_resume_delete_cascades_only_configuration(self):
        endpoint = Endpoint.objects.create(
            project=self.project, name="Receiver", url="https://example.com",
        )
        route = EventRoute.objects.create(source=self.source, endpoint=endpoint)
        path = self.path(self.source)
        self.assertEqual(self.client.delete(path).status_code, 409)
        paused = self.client.patch(path, {"is_active": False}, format="json")
        self.assertEqual(paused.status_code, 200, paused.data)
        self.assertEqual(paused.data["state"], "paused")
        active = self.client.patch(path, {"is_active": True}, format="json")
        self.assertEqual(active.status_code, 200, active.data)
        self.assertEqual(active.data["state"], "active")
        self.client.patch(path, {"is_active": False}, format="json")
        self.assertEqual(self.client.delete(path).status_code, 204)
        self.assertFalse(EventRoute.objects.filter(pk=route.pk).exists())
        self.assertTrue(Endpoint.objects.filter(pk=endpoint.pk).exists())

    def test_scope_and_role_are_enforced(self):
        source = self.create_source(self.other)
        self.assertEqual(self.client.get(self.path(source)).status_code, 404)
        self.assertEqual(self.client.delete(self.path(source, self.other)).status_code, 404)
        self.member.role = AccountMembership.Role.VIEWER
        self.member.save(update_fields=["role"])
        path = self.path(self.source)
        self.assertEqual(self.client.get(path).status_code, 200)
        self.assertEqual(
            self.client.patch(path, {"is_active": False}, format="json").status_code, 403,
        )
        self.assertEqual(self.client.delete(path).status_code, 403)

    def test_go_pause_needs_exact_revision_and_never_deletes_retained_history(self):
        managed = self.create_source(self.project, go_managed=True)
        path = self.path(managed)
        response_data = {
            "project": str(self.project.pk), "source": str(managed.pk),
            "revision": managed.updated_at.isoformat(), "published": True,
            "paused": False, "has_history": False,
        }
        with patch("apps.events.go_history._read_v3", side_effect=lambda *a, **kw: response_data):
            response = self.client.patch(path, {"is_active": False}, format="json")
            self.assertEqual(response.status_code, 202, response.data)
            self.assertEqual(response.data["state"], "pending")
            self.assertEqual(self.client.delete(path).status_code, 409)
            managed.refresh_from_db()
            sealed, revisions = seal_managed_source_projection(self.project.pk, b"i" * 32)
            self.assertNotIn(managed.pk, dict(sealed))
            self.assertEqual(revisions[managed.pk], managed.updated_at)
            response_data.update(
                revision=managed.updated_at.isoformat(), published=False, paused=True,
                has_history=True,
            )
            self.assertEqual(self.client.get(path).data["state"], "paused")
            self.assertEqual(self.client.delete(path).status_code, 409)
            response_data["has_history"] = False
            self.assertEqual(self.client.delete(path).status_code, 204)

    def test_native_pause_preserves_projection_and_resume_checks_current_provider(self):
        self.project.django_admission_epoch = uuid4()
        self.project.save(update_fields=["django_admission_epoch"])
        source = IncomingSource.objects.create(
            project=self.project, name="Native checkout", provider="checkout",
            signing_secret="fixture-provider-signing-secret", go_managed=True,
        )
        endpoint = Endpoint.objects.create(
            project=self.project, name="Receiver", url="https://example.com",
        )
        EventRoute.objects.create(source=source, endpoint=endpoint)
        sealed, revisions = seal_managed_source_projection(self.project.pk, b"k" * 32, fleet=True)
        self.assertIn(source.pk, dict(sealed))
        self.assertEqual(revisions[source.pk], source.updated_at)
        path = self.path(source)
        self.assertEqual(
            self.client.patch(path, {"is_active": False}, format="json").status_code, 202,
        )
        source.refresh_from_db()
        with patch(
            "apps.controlplane.go_inbound_sync.NATIVE_SETUP_PROVIDERS", (),
        ):
            sealed, revisions = seal_managed_source_projection(
                self.project.pk, b"k" * 32, fleet=True,
            )
        self.assertNotIn(source.pk, dict(sealed))
        self.assertEqual(revisions[source.pk], source.updated_at)
        # A paused native provider cannot resume after its rollout is withdrawn.
        with patch("apps.ingress.control_api._native_setup", return_value=("", ())):
            self.assertEqual(
                self.client.patch(path, {"is_active": True}, format="json").status_code, 400,
            )
        source.refresh_from_db()
        self.assertFalse(source.is_active)
        with patch(
            "apps.ingress.control_api._native_setup",
            return_value=("https://edge.test", ("checkout",)),
        ):
            self.assertEqual(
                self.client.patch(path, {"is_active": True}, format="json").status_code, 202,
            )
        source.refresh_from_db()
        sealed, revisions = seal_managed_source_projection(self.project.pk, b"k" * 32, fleet=True)
        self.assertIn(source.pk, dict(sealed))
        self.assertEqual(revisions[source.pk], source.updated_at)

    def test_state_requires_boolean(self):
        self.assertEqual(
            self.client.patch(self.path(self.source), {"is_active": "false"},
                              format="json").status_code, 400,
        )

    def test_patch_rechecks_role_after_waiting_for_mutation_locks(self):
        def lock_and_downgrade(project, source_id):
            result = _locked_source(project, source_id)
            AccountMembership.objects.filter(pk=self.member.pk).update(
                role=AccountMembership.Role.VIEWER,
            )
            return result

        with patch("apps.ingress.source_lifecycle._locked_source", side_effect=lock_and_downgrade):
            response = self.client.patch(
                self.path(self.source), {"is_active": False}, format="json",
            )
        self.assertEqual(response.status_code, 403)
        self.source.refresh_from_db()
        self.assertTrue(self.source.is_active)

    def test_patch_rechecks_token_expiry_after_waiting_for_mutation_locks(self):
        def lock_and_expire(project, source_id):
            result = _locked_source(project, source_id)
            ControlToken.objects.filter(pk=self.token.pk).update(
                expires_at=timezone.now() - timedelta(seconds=1),
            )
            return result

        with patch("apps.ingress.source_lifecycle._locked_source", side_effect=lock_and_expire):
            response = self.client.patch(
                self.path(self.source), {"is_active": False}, format="json",
            )
        self.assertEqual(response.status_code, 401)
        self.source.refresh_from_db()
        self.assertTrue(self.source.is_active)

    def test_delete_rechecks_scope_and_revocation_after_observation(self):
        self.source.is_active = False
        self.source.save(update_fields=["is_active", "updated_at"])
        for revoked_field in ("membership", "token", "project", "workspace", "user"):
            with self.subTest(revoked_field=revoked_field):
                def observe_and_revoke(project, _source, revoked_field=revoked_field):
                    if revoked_field == "membership":
                        AccountMembership.objects.filter(pk=self.member.pk).update(is_active=False)
                    elif revoked_field == "token":
                        ControlToken.objects.filter(pk=self.token.pk).update(
                            is_active=False, revoked_at=timezone.now(),
                        )
                    elif revoked_field == "project":
                        Project.objects.filter(pk=project.pk).update(is_active=False)
                    elif revoked_field == "workspace":
                        Account.objects.filter(pk=project.account_id).update(is_active=False)
                    else:
                        get_user_model().objects.filter(pk=self.member.user_id).update(
                            is_active=False,
                        )
                    return "paused", None

                with patch(
                    "apps.ingress.source_lifecycle._observe", side_effect=observe_and_revoke,
                ):
                    response = self.client.delete(self.path(self.source))
                expected = 401 if revoked_field in ("token", "user") else 404
                self.assertEqual(response.status_code, expected)
                self.assertTrue(IncomingSource.objects.filter(pk=self.source.pk).exists())
                AccountMembership.objects.filter(pk=self.member.pk).update(is_active=True)
                ControlToken.objects.filter(pk=self.token.pk).update(
                    is_active=True, revoked_at=None,
                )
                Project.objects.filter(pk=self.project.pk).update(is_active=True)
                Account.objects.filter(pk=self.project.account_id).update(is_active=True)
                get_user_model().objects.filter(pk=self.member.user_id).update(is_active=True)

    @override_settings(GO_DASHBOARD_ORIGIN="http://private.invalid")
    def test_source_state_requires_canonical_private_path(self):
        from apps.events.go_history import private_history_v2_url

        path = f"inbound-sources/{uuid4()}/state/"
        url = "http://private.invalid/internal/v2/history/" + path
        self.assertEqual(private_history_v2_url(path), url)
        for invalid in (path + "?x=1", path + "../", path.upper(), "inbound-sources/not-id/state/"):
            with self.assertRaises(ValueError):
                private_history_v2_url(invalid)
