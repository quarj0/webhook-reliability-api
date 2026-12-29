"""Current dashboard HTTP signing-secret operations and exact tenant scope."""

import hashlib
from datetime import timedelta
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from apps.billing.models import WorkspaceEnterpriseContract
from apps.controlplane.models import AccountMembership, ControlToken, UserMFA, WorkspaceAuditEvent
from apps.security.models import (
    WorkspaceSAMLBinding,
    WorkspaceSAMLConfiguration,
    WorkspaceSAMLSession,
)
from apps.webhooks.models import Account, Endpoint, Project


@override_settings(DASHBOARD_OPTIONAL_MFA=True)
class DashboardDestinationSecretsTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(
            username="dashboard-secret@example.invalid", email="dashboard-secret@example.invalid",
        )
        self.workspace = Account.objects.create(name="Secret fixture", slug="secret-fixture")
        self.foreign = Account.objects.create(name="Foreign fixture", slug="foreign-fixture")
        self.project = Project.objects.create(account=self.workspace, name="Main", slug="main")
        self.sibling = Project.objects.create(
            account=self.workspace, name="Sibling", slug="sibling",
        )
        self.foreign_project = Project.objects.create(
            account=self.foreign, name="Foreign", slug="foreign",
        )
        self.member = AccountMembership.objects.create(
            account=self.workspace, user=self.user, role=AccountMembership.Role.DEVELOPER,
        )
        AccountMembership.objects.create(
            account=self.foreign, user=self.user, role=AccountMembership.Role.DEVELOPER,
        )
        self.endpoint = Endpoint.objects.create(
            project=self.project, name="Receiver", url="https://example.com/hooks",
        )
        self.sibling_endpoint = Endpoint.objects.create(
            project=self.sibling, name="Sibling", url="https://example.com/sibling",
        )
        self.foreign_endpoint = Endpoint.objects.create(
            project=self.foreign_project, name="Foreign", url="https://example.com/foreign",
        )
        self.mfa = UserMFA.objects.create(
            user=self.user, encrypted_secret="", enrollment_deferred=True,
        )
        self.client = APIClient()
        self.token = self.authenticate()

    def authenticate(self, *, name="Dashboard session", deferred=True, verified=False):
        token, raw = ControlToken.issue(
            user=self.user, name=name, expires_at=timezone.now()+timedelta(hours=1),
            dashboard_without_mfa=deferred, mfa_verified=verified,
            login_method=ControlToken.LoginMethod.EMAIL_CODE,
        )
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {raw}")
        return token

    def path(self, action, *, project=None, endpoint=None):
        return (
            f"/control/v2/projects/{(project or self.project).pk}/"
            f"destinations/{(endpoint or self.endpoint).pk}/dashboard-{action}-secret/"
        )

    def rotate(self, revision=None):
        return self.client.post(self.path("rotate"),{
            "confirm":True,
            "expected_updated_at":(revision or self.endpoint.updated_at).isoformat(),
        },format="json",secure=True)

    def test_explicit_reveal_copy_source_and_guarded_rotation(self):
        original=self.endpoint.signing_secret
        revision=self.endpoint.updated_at
        revealed=self.client.post(self.path("reveal"),{},format="json",secure=True)
        self.assertEqual(revealed.status_code,200,revealed.data)
        self.assertEqual(revealed.data,{"endpoint":str(self.endpoint.pk),"signing_secret":original})
        self.assertEqual(revealed["Cache-Control"],"private, no-store")
        self.assertEqual(self.client.get(self.path("reveal"),secure=True).status_code,405)
        rotated=self.rotate(revision)
        self.assertEqual(rotated.status_code,200,rotated.data)
        self.assertNotIn("signing_secret",rotated.data)
        self.assertEqual(rotated["Cache-Control"],"private, no-store")
        self.endpoint.refresh_from_db()
        self.assertNotEqual(self.endpoint.signing_secret,original)
        current=self.endpoint.signing_secret
        replay=self.rotate(revision)
        self.assertEqual(replay.status_code,409,replay.data)
        self.endpoint.refresh_from_db()
        self.assertEqual(self.endpoint.signing_secret,current)
        copied=self.client.post(self.path("reveal"),{},format="json",secure=True)
        self.assertEqual(copied.data["signing_secret"],current)
        actions=list(WorkspaceAuditEvent.objects.filter(account=self.workspace).values(
            "action","subject","metadata",
        ))
        self.assertCountEqual([row["action"] for row in actions],[
            "destination_signing_secret_revealed","destination_signing_secret_rotated",
            "destination_signing_secret_revealed",
        ])
        for row in actions:
            self.assertEqual(row["subject"],str(self.endpoint.pk))
            self.assertEqual(row["metadata"],{"project_id":str(self.project.pk)})
        self.assertNotIn(original,str(actions))
        self.assertNotIn(current,str(actions))

    def test_scope_role_session_and_freshness_fail_closed(self):
        for endpoint in (self.sibling_endpoint,self.foreign_endpoint):
            response = self.client.post(
                self.path("reveal", endpoint=endpoint), {}, format="json", secure=True,
            )
            self.assertEqual(response.status_code,404,response.data)
            self.assertNotIn("signing_secret",response.data)
        ControlToken.objects.filter(pk=self.token.pk).update(
            created_at=timezone.now()-timedelta(minutes=16),
        )
        stale=self.client.post(self.path("reveal"),{},format="json",secure=True)
        self.assertEqual(stale.status_code,403,stale.data)
        self.assertEqual(stale.data["code"],"DESTINATION_REAUTH_REQUIRED")
        self.authenticate(name="Management token",deferred=False)
        self.assertEqual(
            self.client.post(self.path("reveal"), {}, format="json", secure=True).status_code, 403,
        )
        self.authenticate()
        AccountMembership.objects.filter(pk=self.member.pk).update(
            role=AccountMembership.Role.VIEWER,
        )
        self.assertEqual(
            self.client.post(self.path("reveal"), {}, format="json", secure=True).status_code, 403,
        )
        self.assertEqual(self.rotate().status_code,403)
        self.assertFalse(WorkspaceAuditEvent.objects.filter(
            account=self.workspace,action__startswith="destination_signing_secret_",
        ).exists())

    def test_actual_saml_binding_cannot_cross_workspace_even_with_membership(self):
        now=timezone.now()
        contract=WorkspaceEnterpriseContract.objects.create(
            workspace=self.workspace,reference="synthetic-saml-destination-secret",
            valid_from=now-timedelta(days=1),valid_until=now+timedelta(days=1),
        )
        config=WorkspaceSAMLConfiguration.objects.create(
            account=self.workspace,enterprise_contract=contract,
            certificate_expires_at=now+timedelta(days=1),
        )
        binding=WorkspaceSAMLBinding.objects.create(
            membership=self.member,configuration=config,
            configuration_revision=config.revision,trust_updated_at=config.updated_at,
            subject_digest="a"*64,membership_updated_at=self.member.updated_at,
        )
        UserMFA.objects.filter(pk=self.mfa.pk).update(
            confirmed_at=now-timedelta(minutes=1),enrollment_deferred=False,
        )
        prefix=uuid4().hex[:16]
        raw=f"whrsam_{prefix}_synthetic-dashboard-session"
        token=ControlToken.objects.create(
            user=self.user,name="Dashboard session",login_method=ControlToken.LoginMethod.SAML,
            prefix=prefix,token_hash=hashlib.sha256(raw.encode()).hexdigest(),last_four=raw[-4:],
            mfa_verified_at=now,expires_at=now+timedelta(minutes=30),
        )
        WorkspaceSAMLSession.objects.create(
            token=token,binding=binding,configuration_revision=config.revision,
        )
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {raw}")
        own=self.client.post(self.path("reveal"),{},format="json",secure=True)
        self.assertEqual(own.status_code,200,own.data)
        foreign=self.client.post(
            self.path("reveal",project=self.foreign_project,endpoint=self.foreign_endpoint),
            {},format="json",secure=True,
        )
        self.assertEqual(foreign.status_code,403,foreign.data)
        self.assertNotIn("signing_secret",foreign.data)
        WorkspaceSAMLBinding.objects.filter(pk=binding.pk).update(invalidated_at=timezone.now())
        revoked=self.client.post(self.path("reveal"),{},format="json",secure=True)
        self.assertIn(revoked.status_code,(401,403))
        self.assertNotIn("signing_secret",revoked.data)
