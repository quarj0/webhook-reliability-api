from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier
from unittest.mock import patch

from django.db import close_old_connections, connection
from django.test import TestCase, TransactionTestCase, override_settings
from django.utils import timezone
from rest_framework.exceptions import PermissionDenied

from apps.billing.resource_limits import active_api_key_limit
from apps.controlplane.models import ProjectSubscription
from apps.projects.creation import create_project
from apps.webhooks.models import Account, APIKey
from tests.project_fixtures import grant_test_team


def project_for(name):
    account = Account.objects.create(name=name, slug=name)
    return create_project(account_id=account.pk, name=name, slug=name)


@override_settings(
    HOOKSTRIDE_FREE_ACTIVE_API_KEY_LIMIT=1,
    HOOKSTRIDE_TEAM_ACTIVE_API_KEY_LIMIT=2,
    HOOKSTRIDE_FLEX_ACTIVE_API_KEY_LIMIT=3,
)
class APIKeyCapacityTests(TestCase):
    def test_expired_and_revoked_keys_release_slots(self):
        project = project_for("key-slots")
        first, _ = APIKey.issue(project=project, name="first")
        with self.assertRaises(PermissionDenied) as error:
            APIKey.issue(project=project, name="blocked")
        self.assertEqual(error.exception.detail["code"], "PROJECT_API_KEY_LIMIT")
        first.expires_at = timezone.now() - timedelta(seconds=1)
        first.save(update_fields=["expires_at"])
        second, _ = APIKey.issue(project=project, name="second")
        second.revoke()
        APIKey.issue(project=project, name="third")
        self.assertEqual(APIKey.objects.filter(project=project).count(), 3)

    def test_rotation_neutral_even_after_downgrade_and_rolls_back_on_failure(self):
        project = project_for("key-rotation")
        grant_test_team(project.account, project)
        first, _ = APIKey.issue(project=project, name="first")
        APIKey.issue(project=project, name="second")
        ProjectSubscription.objects.filter(project=project).update(status="past_due")
        self.assertEqual(active_api_key_limit(project), 1)
        with (
            patch("apps.webhooks.models.generate_api_key_material", side_effect=RuntimeError),
            self.assertRaises(RuntimeError),
        ):
            APIKey.issue(project=project, name=first.name, replacing=first)
        first.refresh_from_db()
        self.assertTrue(first.is_usable())
        replacement, raw = APIKey.issue(project=project, name=first.name, replacing=first)
        first.refresh_from_db()
        self.assertFalse(first.is_usable())
        self.assertTrue(replacement.matches(raw))
        self.assertEqual(APIKey.objects.filter(project=project, is_active=True).count(), 2)
        with self.assertRaises(PermissionDenied):
            APIKey.issue(project=project, name="new")
        with self.assertRaises(PermissionDenied):
            APIKey.issue(project=project, name="again", replacing=first)

    def test_foreign_replacement_rejected(self):
        project = project_for("key-owner")
        other = project_for("key-other")
        foreign, _ = APIKey.issue(project=other, name="foreign")
        with self.assertRaises(PermissionDenied):
            APIKey.issue(project=project, name="invalid", replacing=foreign)
        foreign.refresh_from_db()
        self.assertTrue(foreign.is_usable())
        self.assertFalse(APIKey.objects.filter(project=project).exists())
        APIKey.issue(project=project, name="independent")

    def test_team_precedes_flex_and_unset_caps_preserve_legacy(self):
        project = project_for("key-team")
        grant_test_team(project.account, project)
        sibling = create_project(account_id=project.account_id, name="sibling", slug="sibling")
        ProjectSubscription.objects.filter(project=sibling).update(plan_code="flex")
        self.assertEqual(active_api_key_limit(sibling), 2)
        with self.settings(HOOKSTRIDE_TEAM_ACTIVE_API_KEY_LIMIT=None):
            for i in range(4):
                APIKey.issue(project=sibling, name=f"key-{i}")


@override_settings(HOOKSTRIDE_FREE_ACTIVE_API_KEY_LIMIT=1)
class APIKeyCapacityConcurrencyTests(TransactionTestCase):
    def test_two_issuers_cannot_claim_one_slot(self):
        if connection.vendor != "postgresql":
            self.skipTest("Requires PostgreSQL row locks.")
        project = project_for("key-race")
        barrier = Barrier(2)

        def issue(name):
            close_old_connections()
            try:
                barrier.wait(timeout=5)
                APIKey.issue(project=project, name=name)
                return True
            except PermissionDenied:
                return False
            finally:
                close_old_connections()

        with ThreadPoolExecutor(2) as workers:
            self.assertCountEqual(list(workers.map(issue, ["one", "two"])), [True, False])
        self.assertEqual(APIKey.objects.filter(project=project).count(), 1)
