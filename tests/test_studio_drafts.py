"""Session-scoped Studio preferences tested against the actual database."""

from datetime import timedelta
from uuid import uuid4

from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import connection
from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from apps.controlplane.account_erasure import freeze_account
from apps.controlplane.models import (
    AccountErasure,
    AccountMembership,
    ControlToken,
    UserPublicIdentity,
)
from apps.destinations.models import StudioDraft
from apps.destinations.studio_drafts import _decrypt
from apps.ingress import models as testing_models
from apps.projects.deletion import deactivate_project
from apps.webhooks.models import Account, APIKey, Endpoint, Event, Project


@override_settings(SECRET_KEY="test-only-studio-draft-secret-not-used-outside-fixture-" * 2)
class StudioDraftTests(TestCase):
    def setUp(self):
        self.enterContext(override_settings(CACHES={
            **settings.CACHES,
            "default": {
                "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
                "LOCATION": f"studio-draft-{uuid4()}",
            },
        }))
        self.user = get_user_model().objects.create_user(username="draft-author")
        self.second = get_user_model().objects.create_user(username="draft-second")
        self.workspace = Account.objects.create(name="Fixture", slug="draft-workspace")
        self.project = Project.objects.create(
            account=self.workspace, name="Production", slug="prod",
        )
        self.sibling = Project.objects.create(
            account=self.workspace, name="Sibling", slug="sibling",
        )
        self.testing = testing_models.TestingWorkspaceProject.objects.create(
            account=self.workspace, name="Testing",
        )
        self.member = self.membership(self.user)
        self.membership(self.second)
        self.endpoint = Endpoint.objects.create(
            project=self.project, name="Receiver", url="https://receiver.example.invalid",
        )
        self.foreign_endpoint = Endpoint.objects.create(
            project=self.sibling, name="Sibling", url="https://sibling.example.invalid",
        )
        self.client, self.token = self.session(self.user)
        self.raw = (
            '{ "number": 9007199254740993, "a":1, "a":2, '
            '"exponent":1e+02, "token":"order-tag" }\n'
        )
        self.draft = {
            "revision": None, "destination": str(self.endpoint.pk),
            "event_type": " fixture.custom ", "payload_json": self.raw,
        }

    def membership(self, user):
        return AccountMembership.objects.create(
            account=self.workspace, user=user, role=AccountMembership.Role.DEVELOPER,
        )

    def session(self, user, name="Dashboard session", *, actor=None):
        token, raw = ControlToken.issue(
            user=user, name=name, expires_at=timezone.now() + timedelta(minutes=5),
        )
        client = APIClient()
        client.credentials(
            HTTP_AUTHORIZATION=f"Bearer {raw}",
            HTTP_X_HOOKSTRIDE_STUDIO_ACTOR=str(UserPublicIdentity.for_user(actor or user)),
            HTTP_X_HOOKSTRIDE_STUDIO_WORKSPACE=str(self.workspace.pk),
            HTTP_X_HOOKSTRIDE_PROJECT_ENVIRONMENT="v1:production",
        )
        return client, token

    def url(self, project=None):
        return f"/control/v2/projects/{(project or self.project).pk}/studio-draft/"

    def save(self, data=None, client=None):
        return (client or self.client).put(self.url(), data or self.draft, format="json")

    def test_restores_exact_json_after_new_session_and_private_ciphertext_at_rest(self):
        before = self.client.get(self.url())
        self.assertEqual(before.status_code, 200)
        self.assertIsNone(before.data["draft"])
        self.assertIsNone(before.data["revision"])
        saved = self.save()
        self.assertEqual(saved.status_code, 200)
        self.assertEqual(saved["Cache-Control"], "private, no-store")
        self.assertNotIn("draft", saved.data)
        row = StudioDraft.objects.get(membership=self.member, project=self.project)
        self.assertNotIn(self.raw, row.ciphertext)
        self.assertNotIn("fixture.custom", row.ciphertext)
        self.assertNotIn(str(self.endpoint.pk), row.ciphertext)
        self.token.revoke()
        self.assertIn(self.client.get(self.url()).status_code, (401, 403))
        reopened, _ = self.session(self.user)
        result = reopened.get(self.url())
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.data["draft"], {
            key: value for key, value in self.draft.items() if key != "revision"
        })
        self.assertEqual(result.data["revision"], saved.data["revision"])
        self.assertEqual(result["Cache-Control"], "private, no-store")
        self.assertEqual(APIKey.objects.count(), 0)
        self.assertEqual(Event.objects.count(), 0)

    def test_revision_conflict_invalid_edits_and_cross_scope_do_not_overwrite(self):
        saved = self.save()
        self.assertEqual(saved.status_code, 200)
        revision = saved.data["revision"]
        for body, code in (
            ({**self.draft, "payload_json": "{"}, 400),
            ({**self.draft, "payload_json": '"' + "€" * 100_000 + '"'}, 400),
            ({**self.draft, "delivery_key": "fixture-credential"}, 400),
            ({**self.draft, "destination": str(self.foreign_endpoint.pk)}, 404),
        ):
            self.assertEqual(self.save({**body, "revision": revision}).status_code, code)
        credential = "whrks_" + "a" * 16 + "_" + "B" * 43
        # Duplicate keys and Unicode escapes cannot hide a recognized
        # platform credential from the draft-only retention guard.
        for patch in (
            {"payload_json": '{"key":"' + credential + '","key":"replacement"}'},
            {"payload_json": '{"key":"\\u0077' + credential[1:] + '"}'},
            {"event_type": credential},
        ):
            rejected = self.save({**self.draft, **patch, "revision": revision})
            self.assertEqual(rejected.status_code, 400)
            self.assertEqual(rejected.data["code"], "STUDIO_CREDENTIAL_NOT_SAVED")
            self.assertNotIn(credential, str(rejected.data))
        prior = self.client.get(self.url()).data
        self.assertEqual(prior["revision"], revision)
        self.assertEqual(prior["draft"]["payload_json"], self.raw)
        changed = self.save({**self.draft, "revision": revision, "payload_json": '{"last":true}'})
        self.assertEqual(changed.status_code, 200)
        stale = self.save({**self.draft, "revision": revision})
        self.assertEqual(stale.status_code, 409)
        self.assertEqual(stale["Cache-Control"], "private, no-store")
        self.assertEqual(self.client.get(self.url()).data["draft"]["payload_json"], '{"last":true}')
        self.assertEqual(StudioDraft.objects.count(), 1)
        second, _ = self.session(self.second)
        self.assertIsNone(second.get(self.url()).data["draft"])
        # The newly signed-in user carries an earlier tab's actor header.
        stale_actor, _ = self.session(self.second, actor=self.user)
        self.assertEqual(stale_actor.get(self.url()).status_code, 403)
        self.assertIsNone(self.client.get(self.url(self.sibling)).data["draft"])
        self.assertEqual(self.client.get(self.url(self.testing)).status_code, 404)
        self.assertEqual(self.client.put(
            self.url(self.testing), self.draft, format="json",
        ).status_code, 404)
        account = Account.objects.create(name="Other", slug="other-drafts")
        foreign = Project.objects.create(account=account, name="Foreign", slug="foreign")
        self.assertEqual(self.client.get(self.url(foreign)).status_code, 404)
        self.assertEqual(second.put(self.url(), {
            **self.draft, "revision": changed.data["revision"],
        }, format="json").status_code, 409)
        self.assertEqual(StudioDraft.objects.count(), 1)

    def test_denies_management_revoked_roles_credential_injection_and_row_swaps(self):
        self.assertEqual(self.save().status_code, 200)
        management, _ = self.session(self.user, name="Management token")
        self.assertEqual(management.get(self.url()).status_code, 403)
        self.assertEqual(management.put(self.url(), self.draft, format="json").status_code, 403)
        self.assertEqual(self.client.get(
            self.url(), HTTP_X_HOOKSTRIDE_DELIVERY_KEY="synthetic",
        ).status_code, 400)
        self.assertEqual(self.client.put(
            self.url(), self.draft, format="json", HTTP_X_HOOKSTRIDE_DELIVERY_KEY="synthetic",
        ).status_code, 400)
        self.member.role = AccountMembership.Role.VIEWER
        self.member.save(update_fields=["role"])
        self.assertEqual(self.client.get(self.url()).status_code, 403)
        self.assertEqual(self.save().status_code, 403)
        row = StudioDraft.objects.get()
        for member, project in ((self.member, self.sibling), (
            AccountMembership.objects.get(user=self.second, account=self.workspace), self.project,
        )):
            with self.assertRaises(ValueError):
                _decrypt(member, project, row)
        # Database-level non-owner denial is in addition to application
        # identity+project+workspace checks and the ciphertext's scope binding.
        if connection.vendor == "postgresql":
            with connection.cursor() as cursor:
                cursor.execute(
                    "SELECT relrowsecurity FROM pg_class WHERE oid = "
                    "'destinations_studiodraft'::regclass"
                )
                self.assertTrue(cursor.fetchone()[0])
                # Even an accidentally granted table SELECT is not a
                # non-owner read authority. Roll back this fixture-only role.
                cursor.execute("CREATE ROLE studio_fixture_nonowner NOLOGIN")
                cursor.execute(
                    "GRANT SELECT ON destinations_studiodraft TO studio_fixture_nonowner",
                )
                cursor.execute("SET LOCAL ROLE studio_fixture_nonowner")
                try:
                    cursor.execute("SELECT count(*) FROM destinations_studiodraft")
                    self.assertEqual(cursor.fetchone()[0], 0)
                finally:
                    cursor.execute("RESET ROLE")

    def test_soft_project_deletion_erases_draft(self):
        self.assertEqual(self.save().status_code, 200)
        self.member.role = AccountMembership.Role.OWNER
        self.member.save(update_fields=["role"])
        deactivate_project(
            project=self.project, actor=self.user, confirmation_name=self.project.name,
        )
        self.assertFalse(StudioDraft.objects.exists())

    def test_account_freeze_erases_only_its_draft_in_shared_workspace(self):
        self.assertEqual(self.save().status_code, 200)
        second, _ = self.session(self.second)
        self.assertEqual(self.save(client=second).status_code, 200)
        job = AccountErasure.objects.create(
            user=self.user, expires_at=timezone.now() + timedelta(minutes=1), workspace_ids=[],
        )
        freeze_account(job)
        self.assertFalse(StudioDraft.objects.filter(membership=self.member).exists())
        self.assertTrue(StudioDraft.objects.filter(membership__user=self.second).exists())

    def test_hard_deletion_cascades_draft(self):
        self.assertEqual(self.save().status_code, 200)
        self.member.delete()
        self.assertFalse(StudioDraft.objects.exists())
