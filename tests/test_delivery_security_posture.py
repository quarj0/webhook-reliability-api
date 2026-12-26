from datetime import timedelta
from unittest.mock import patch
from urllib.parse import parse_qs, urlencode, urlsplit
from uuid import uuid4

import httpx
import pytest
from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from apps.controlplane.models import AccountMembership, ControlToken, UserMFA
from apps.events.go_history import GoHistoryUnavailable, delivery_security_observation
from apps.ingress.models import TestingWorkspaceProject
from apps.security.models import WorkspaceSAMLSession
from apps.webhooks.models import Account, APIKey, Project
from tests import test_saml_workspace_login as saml_fixture

configured = saml_fixture.configured


def path(project):
    return f"/control/v2/projects/{project.pk}/delivery-security/"


class DeliverySecurityPostureTests(TestCase):
    def setUp(self):
        user = get_user_model().objects.create_user(username="posture-user@example.com")
        self.account = Account.objects.create(name="Posture owner", slug="posture-owner")
        self.membership = AccountMembership.objects.create(
            account=self.account, user=user, role="viewer"
        )
        self.token, token = ControlToken.issue(
            user=user,
            name="Dashboard session",
            expires_at=timezone.now() + timedelta(hours=1),
            mfa_verified=True,
        )
        self.client = APIClient()
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {token}")
        self.project = Project.objects.create(account=self.account, name="Production", slug="prod")

    def test_policy_is_read_only_and_uncommissioned_not_attested(self):
        with patch("apps.events.go_history.delivery_security_observation") as read:
            result = self.client.get(path(self.project))
            self.assertEqual(result.status_code, 200, result.data)
            self.assertEqual(
                result.data,
                {
                    "project_id": str(self.project.pk),
                    "environment": "production",
                    "policy_version": 1,
                    "public_destination_policy": "required",
                    "diagnostic_redaction_policy": "required",
                    "runtime_verification": "not_attested",
                    "observed_at": None,
                },
            )
            self.assertEqual(result["Cache-Control"], "private, no-store")
            self.assertEqual(self.client.post(path(self.project), {}).status_code, 405)
            self.assertEqual(self.client.patch(path(self.project), {}).status_code, 405)
            self.assertEqual(self.client.delete(path(self.project)).status_code, 405)
            self.assertEqual(
                self.client.get(path(self.project) + "?project=other").status_code, 400
            )
            read.assert_not_called()

    def test_exact_project_role_membership_and_testing_scope(self):
        other = Account.objects.create(name="Other", slug="other-posture")
        hidden = Project.objects.create(account=other, name="Other", slug="other")
        testing = uuid4()
        testing = TestingWorkspaceProject.objects.create(account=self.account, name="Testing")
        with patch("apps.events.go_history.delivery_security_observation") as read:
            self.assertEqual(self.client.get(path(testing)).status_code, 404)
            self.assertEqual(APIClient().get(path(self.project)).status_code, 401)
            self.assertEqual(self.client.get(path(hidden)).status_code, 404)
            self.assertEqual(
                self.client.get(f"/control/v2/projects/{testing}/delivery-security/").status_code,
                404,
            )
            self.project.is_active = False
            self.project.save(update_fields=["is_active"])
            self.assertEqual(self.client.get(path(self.project)).status_code, 404)
            self.project.is_active = True
            self.project.save(update_fields=["is_active"])
            self.membership.is_active = False
            self.membership.save(update_fields=["is_active"])
            self.assertEqual(self.client.get(path(self.project)).status_code, 404)
            read.assert_not_called()

    def test_project_api_key_cannot_read_control_plane_policy(self):
        _, raw = APIKey.issue(project=self.project, name="Legacy")
        client = APIClient()
        client.credentials(HTTP_AUTHORIZATION=f"Bearer {raw}")
        self.assertIn(client.get(path(self.project)).status_code, (401, 403))

    def test_recent_worker_observation_exact_handoff_and_safe_unknown(self):
        self.project.django_admission_epoch = uuid4()
        self.project.save(update_fields=["django_admission_epoch"])
        receipt = {
            "project": str(self.project.pk),
            "environment": "production",
            "runtime_verification": "recent_worker_observation",
            "observed_at": timezone.now().isoformat(),
        }
        with patch(
            "apps.events.go_history.delivery_security_observation", return_value=receipt
        ) as read:
            result = self.client.get(path(self.project))
            self.assertEqual(result.status_code, 200, result.data)
            self.assertEqual(result.data["runtime_verification"], "recent_worker_observation")
            self.assertEqual(result.data["observed_at"], receipt["observed_at"])
            read.assert_called_once_with(
                self.project, str(self.project.django_admission_epoch),
            )
            self.assertEqual(
                self.project.django_admission_epoch,
                Project.objects.get(pk=self.project.pk).django_admission_epoch,
            )
        malformed = [
            {**receipt, "project": str(uuid4())},
            {**receipt, "environment": "testing"},
            {**receipt, "runtime_verification": "fleet_verified"},
            {
                **receipt,
                "observed_at": (timezone.now() - timedelta(minutes=15, seconds=1)).isoformat(),
            },
            {**receipt, "observed_at": (timezone.now() + timedelta(hours=1)).isoformat()},
            {**receipt, "network_range": "secret"},
            {**receipt, "observed_at": "invalid"},
            {**receipt, "observed_at": None},
        ]
        for value in malformed:
            with patch("apps.events.go_history.delivery_security_observation", return_value=value):
                result = self.client.get(path(self.project))
                self.assertEqual(result.status_code, 200)
                self.assertEqual(result.data["runtime_verification"], "not_attested")
                self.assertIsNone(result.data["observed_at"])
                self.assertNotIn("network_range", result.data)
        with patch(
            "apps.events.go_history.delivery_security_observation", side_effect=GoHistoryUnavailable
        ):
            result = self.client.get(path(self.project))
            self.assertEqual(result.status_code, 200)
            self.assertEqual(result.data["runtime_verification"], "not_attested")

    def test_membership_revoked_during_private_receipt_read_is_not_disclosed(self):
        self.project.django_admission_epoch = uuid4()
        self.project.save(update_fields=["django_admission_epoch"])

        def revoked(*args, **kwargs):
            AccountMembership.objects.filter(pk=self.membership.pk).update(is_active=False)
            return {
                "project": str(self.project.pk),
                "environment": "production",
                "runtime_verification": "recent_worker_observation",
                "observed_at": timezone.now().isoformat(),
            }

        with patch("apps.events.go_history.delivery_security_observation", side_effect=revoked):
            result = self.client.get(path(self.project))
        self.assertEqual(result.status_code, 404)
        self.assertNotIn("recent_worker_observation", str(result.data))

    def _commissioned_receipt(self):
        self.project.django_admission_epoch = uuid4()
        self.project.save(update_fields=["django_admission_epoch"])
        return {
            "project": str(self.project.pk),
            "environment": "production",
            "runtime_verification": "recent_worker_observation",
            "observed_at": timezone.now().isoformat(),
        }

    def test_original_bearer_revocation_expiry_and_disabled_user_after_read(self):
        receipt = self._commissioned_receipt()
        user_model = get_user_model()
        for mode in ("revoked", "expired", "inactive-user"):
            with self.subTest(mode=mode):
                def changed(*args, mode=mode, **kwargs):
                    if mode == "revoked":
                        ControlToken.objects.filter(pk=self.token.pk).update(
                            is_active=False, revoked_at=timezone.now(),
                        )
                    elif mode == "expired":
                        ControlToken.objects.filter(pk=self.token.pk).update(
                            expires_at=timezone.now() - timedelta(seconds=1),
                        )
                    else:
                        user_model.objects.filter(pk=self.membership.user_id).update(
                            is_active=False,
                        )
                    return receipt

                with patch(
                    "apps.events.go_history.delivery_security_observation", side_effect=changed
                ):
                    result = self.client.get(path(self.project))
                self.assertEqual(result.status_code, 401)
                self.assertNotIn("recent_worker_observation", str(result.data))
                ControlToken.objects.filter(pk=self.token.pk).update(
                    is_active=True, revoked_at=None,
                    expires_at=timezone.now() + timedelta(hours=1),
                )
                user_model.objects.filter(pk=self.membership.user_id).update(is_active=True)

    def test_privileged_mfa_removed_during_read_denies_receipt(self):
        self.membership.role = "owner"
        self.membership.save(update_fields=["role"])
        mfa = UserMFA.objects.create(
            user_id=self.membership.user_id, encrypted_secret="fixture",
            confirmed_at=timezone.now(),
        )
        receipt = self._commissioned_receipt()

        def removed(*args, **kwargs):
            mfa.delete()
            return receipt

        with patch("apps.events.go_history.delivery_security_observation", side_effect=removed):
            result = self.client.get(path(self.project))
        self.assertEqual(result.status_code, 401)
        self.assertNotIn("recent_worker_observation", str(result.data))

    def test_changed_account_or_handoff_discards_old_receipt(self):
        receipt = self._commissioned_receipt()
        other = Account.objects.create(name="Other", slug="posture-race-other")
        member = AccountMembership.objects.create(
            account=other, user_id=self.membership.user_id, role="viewer",
        )
        # Defensive race simulation: some commissioned schema versions prevent
        # project-account changes outright; even across such a race no receipt
        # from the previously authorized account may be disclosed.
        changed = Project.objects.get(pk=self.project.pk)
        changed.account_id = other.pk
        with (
            patch("apps.events.go_history.delivery_security_observation", return_value=receipt),
            patch(
                "apps.destinations.security_posture.get_project_membership",
                side_effect=[(self.project, self.membership), (changed, member)],
            ),
        ):
            result = self.client.get(path(self.project))
        self.assertEqual(result.status_code, 404)
        self.assertNotIn("recent_worker_observation", str(result.data))

        changed = Project.objects.get(pk=self.project.pk)
        changed.django_admission_epoch = uuid4()
        with (
            patch("apps.events.go_history.delivery_security_observation", return_value=receipt),
            patch(
                "apps.destinations.security_posture.get_project_membership",
                side_effect=[(self.project, self.membership), (changed, self.membership)],
            ),
        ):
            result = self.client.get(path(self.project))
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.data["runtime_verification"], "not_attested")
        self.assertIsNone(result.data["observed_at"])

    @override_settings(GO_DASHBOARD_ORIGIN="https://private-fixture.example")
    def test_observation_requires_exact_private_v2_marker_without_legacy_fallback(self):
        receipt = self._commissioned_receipt()
        cases = [
            (404, {"X-Hookstride-Data-Plane": "go"}, False),
            (200, {"X-Hookstride-Data-Plane": "go"}, False),
            (200, {"X-Hookstride-Private-History-V2": "1"}, False),
            (200, {
                "X-Hookstride-Data-Plane": "go", "X-Hookstride-Private-History-V2": "1",
            }, True),
        ]
        for status, headers, accepted in cases:
            with self.subTest(status=status, headers=headers):
                seen = []

                def handler(request, status=status, headers=headers, seen=seen):
                    seen.append(request.url.path)
                    return httpx.Response(status, headers=headers, json=receipt)

                with (
                    httpx.Client(transport=httpx.MockTransport(handler)) as private_client,
                    patch("apps.events.go_history._client", private_client),
                    patch(
                        "apps.events.go_history.project_history_token",
                        return_value="whdr_" + "a1" * 32,
                    ),
                ):
                    args = (self.project, str(self.project.django_admission_epoch))
                    if accepted:
                        self.assertEqual(delivery_security_observation(*args), receipt)
                    else:
                        with self.assertRaises(GoHistoryUnavailable):
                            delivery_security_observation(*args)
                self.assertEqual(seen, ["/internal/v2/history/delivery-security/"])


@pytest.mark.django_db
def test_signed_saml_delivery_security_is_workspace_scoped(configured, tmp_path):
    _, _, own, other, *_ = configured
    client, acs, payload = saml_fixture._start_and_sign(configured, tmp_path)
    accepted = client.post(
        acs, urlencode(payload), content_type="application/x-www-form-urlencoded", secure=True
    )
    assert accepted.status_code == 302
    challenge = parse_qs(urlsplit(accepted["Location"]).fragment)["challenge"][0]
    completed = saml_fixture._complete(client, challenge)
    assert completed.status_code == 200, completed.content
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {completed.data['token']}")
    assert client.get(path(own)).status_code == 200
    assert client.get(path(other)).status_code == 403
    assert client.post(path(own), {}).status_code == 405

@pytest.mark.django_db
def test_signed_saml_revocation_during_private_observation(configured, tmp_path):
    _, _, own, _, *_ = configured
    client, acs, payload = saml_fixture._start_and_sign(configured, tmp_path)
    accepted = client.post(
        acs, urlencode(payload), content_type="application/x-www-form-urlencoded", secure=True
    )
    assert accepted.status_code == 302
    challenge = parse_qs(urlsplit(accepted["Location"]).fragment)["challenge"][0]
    completed = saml_fixture._complete(client, challenge)
    assert completed.status_code == 200, completed.content
    raw = completed.data["token"]
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {raw}")
    own.django_admission_epoch = uuid4()
    own.save(update_fields=["django_admission_epoch"])
    receipt = {
        "project": str(own.pk),
        "environment": "production",
        "runtime_verification": "recent_worker_observation",
        "observed_at": timezone.now().isoformat(),
    }

    def revoked(*args, **kwargs):
        deleted, _ = WorkspaceSAMLSession.objects.filter(
            token__prefix=raw.split("_", 2)[1]
        ).delete()
        assert deleted == 1
        return receipt

    with patch("apps.events.go_history.delivery_security_observation", side_effect=revoked):
        result = client.get(path(own))
    assert result.status_code in (401, 403), result.data
    assert "recent_worker_observation" not in str(result.data)
