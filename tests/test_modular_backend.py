"""Regression checks for the incremental modular-Django migration."""

from django.apps import apps
from django.test import SimpleTestCase

from apps.api_keys.api_views import ProjectAPIKeyListCreateView
from apps.billing.api_views import ProjectSubscriptionView
from apps.billing.views import paystack_webhook
from apps.console.views import create_key
from apps.controlplane import billing, dashboard, mfa, services
from apps.controlplane.views import (
    ProjectAPIKeyListCreateView as LegacyAPIKeys,
)
from apps.controlplane.views import (
    ProjectSubscriptionView as LegacySubscription,
)
from apps.projects.api_views import ProjectDetailView
from apps.security.mfa import check_code
from apps.workspaces.services import register_account


class ModularBackendCompatibilityTests(SimpleTestCase):
    def test_domain_apps_are_registered(self):
        for name in (
            "security",
            "workspaces",
            "billing",
            "console",
            "projects",
            "api_keys",
        ):
            self.assertIsNotNone(apps.get_app_config(name))

    def test_existing_models_keep_app_label_and_table_names(self):
        for model_name in (
            "AccountMembership",
            "ControlToken",
            "ProjectSubscription",
            "BillingRecord",
            "UserMFA",
            "WorkspaceInvitation",
        ):
            model = apps.get_model("controlplane", model_name)
            self.assertEqual(model._meta.app_label, "controlplane")
            self.assertEqual(model._meta.db_table, "controlplane_" + model_name.lower())

    def test_legacy_imports_resolve_to_modular_implementations(self):
        self.assertIs(dashboard.create_key, create_key)
        self.assertIs(billing.paystack_webhook, paystack_webhook)
        self.assertIs(mfa.check_code, check_code)
        self.assertIs(services.register_account, register_account)
        self.assertIs(LegacyAPIKeys, ProjectAPIKeyListCreateView)
        self.assertIs(LegacySubscription, ProjectSubscriptionView)
        self.assertTrue(ProjectDetailView)
