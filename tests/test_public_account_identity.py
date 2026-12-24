"""Public account UUIDs never replace internal ownership checks."""

from datetime import timedelta
from importlib import import_module
from types import SimpleNamespace
from uuid import UUID, uuid4

from django.apps import apps
from django.contrib.auth import get_user_model
from django.db import IntegrityError, connection, transaction
from django.test import TestCase, TransactionTestCase
from django.utils import timezone
from rest_framework.test import APIClient

from apps.controlplane.models import AccountMembership, ControlToken, UserMFA, UserPublicIdentity
from apps.controlplane.serializers import UserSerializer
from apps.webhooks.models import Account


class PublicAccountIdentityTests(TestCase):
    def setUp(self):
        user_model = get_user_model()
        self.owner = user_model.objects.create_user(
            username="public-identity@example.invalid", email="public-identity@example.invalid",
        )
        self.peer = user_model.objects.create_user(
            username="other-identity@example.invalid", email="other-identity@example.invalid",
        )
        self.account = Account.objects.create(name="Own workspace", slug="own-public-identity")
        self.foreign = Account.objects.create(name="Other workspace", slug="other-public-identity")
        AccountMembership.objects.create(user=self.owner, account=self.account, role="owner")
        AccountMembership.objects.create(user=self.peer, account=self.foreign, role="owner")
        for user in (self.owner, self.peer):
            UserMFA.objects.create(
                user=user, encrypted_secret="fixture-only", confirmed_at=timezone.now(),
            )

    def client_for(self, user):
        _, raw = ControlToken.issue(
            user=user, name="Dashboard session", mfa_verified=True,
            expires_at=timezone.now() + timedelta(hours=1),
        )
        client = APIClient()
        client.credentials(HTTP_AUTHORIZATION=f"Bearer {raw}")
        return client

    def test_opaque_identity_stable_across_login_profile_and_workspace_changes(self):
        client = self.client_for(self.owner)
        response = client.get("/control/v2/me/")
        self.assertEqual(response.status_code, 200, response.data)
        identifier = response.data["user"]["public_id"]
        self.assertEqual(UUID(identifier).version, 4)
        self.assertNotEqual(identifier, str(self.owner.pk))
        self.assertEqual(response.data["user"]["id"], self.owner.pk)  # legacy contract
        self.assertEqual(response["Cache-Control"], "private, no-store")
        self.assertEqual(
            {str(row["account_id"]) for row in response.data["memberships"]},
            {str(self.account.pk)},
        )
        self.assertNotEqual(identifier, str(self.account.pk))
        self.assertEqual(UserSerializer(self.owner).data["public_id"], identifier)
        updated = client.patch("/control/v2/me/", {"full_name": "New Name"}, format="json")
        self.assertEqual(updated.status_code, 200, updated.data)
        self.assertEqual(updated.data["public_id"], identifier)
        self.assertEqual(
            self.client_for(self.owner).get("/control/v2/me/").data["user"]["public_id"],
            identifier,
        )

    def test_peer_has_distinct_identity_and_cannot_select_another_account(self):
        first = self.client_for(self.owner).get("/control/v2/me/").data
        other = self.client_for(self.peer).get("/control/v2/me/").data
        self.assertNotEqual(first["user"]["public_id"], other["user"]["public_id"])
        self.assertEqual(
            {str(row["account_id"]) for row in other["memberships"]},
            {str(self.foreign.pk)},
        )
        anonymous = APIClient().get("/control/v2/me/")
        self.assertEqual(anonymous.status_code, 401)

    def test_database_prevents_reassigning_or_rotating_public_id(self):
        identifier = UserPublicIdentity.for_user(self.owner)
        for changes in ({"public_id": uuid4()}, {"user": self.peer}):
            with self.assertRaises(IntegrityError), transaction.atomic():
                UserPublicIdentity.objects.filter(user=self.owner).update(**changes)
        self.assertEqual(UserPublicIdentity.for_user(self.owner), identifier)


    def test_forward_backfill_populates_existing_users_and_new_users_get_stable_ids(self):
        migration = import_module("apps.controlplane.migrations.0016_user_public_identity")
        migration.backfill_public_ids(apps, SimpleNamespace(connection=connection))
        first = UserPublicIdentity.objects.get(user=self.owner).public_id
        second = UserPublicIdentity.objects.get(user=self.peer).public_id
        self.assertNotEqual(first, second)
        self.assertEqual(UserPublicIdentity.for_user(self.owner), first)
        later = get_user_model().objects.create_user(username="later-public@example.invalid")
        generated = UserPublicIdentity.for_user(later)
        self.assertEqual(generated.version, 4)
        self.assertEqual(UserPublicIdentity.for_user(later), generated)


class PublicIdentityErasureTests(TransactionTestCase):
    def test_legacy_parent_delete_cascades_without_new_model_collector(self):
        user = get_user_model().objects.create_user(username="legacy-erasure@example.invalid")
        UserPublicIdentity.for_user(user)
        user_id = user.pk
        # Old images do not know the new identity model. A raw parent deletion
        # exercises the database-only FK behavior required by rollback erasure.
        with transaction.atomic(), connection.cursor() as cursor:
            cursor.execute("DELETE FROM auth_user WHERE id = %s", [user_id])
        self.assertFalse(UserPublicIdentity.objects.filter(user_id=user_id).exists())

    def test_current_orm_erasure_cascades(self):
        user = get_user_model().objects.create_user(username="orm-erasure@example.invalid")
        UserPublicIdentity.for_user(user)
        user_id = user.pk
        user.delete()
        self.assertFalse(UserPublicIdentity.objects.filter(user_id=user_id).exists())

    def test_postgres_does_not_allow_identifier_delete_while_parent_exists(self):
        if connection.vendor != "postgresql":
            self.skipTest("PostgreSQL deferred constraint guard")
        user = get_user_model().objects.create_user(username="preserve-id@example.invalid")
        identifier = UserPublicIdentity.for_user(user)
        with self.assertRaises(IntegrityError), transaction.atomic():
            UserPublicIdentity.objects.filter(user=user).delete()
        self.assertEqual(UserPublicIdentity.for_user(user), identifier)
