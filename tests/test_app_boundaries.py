"""Regression coverage for the modular Django app boundaries."""

from importlib import import_module

from django.apps import apps
from django.test import SimpleTestCase

from apps.controlplane.models import (
    AccountMembership,
    BillingRecord,
    EmailChallenge,
    UserMFA,
    WorkspaceInvitation,
)


class ModuleCompatibilityTests(SimpleTestCase):
    def test_feature_apps_are_registered(self):
        for label in ("accounts", "security", "billing", "workspaces", "console"):
            with self.subTest(app=label):
                self.assertEqual(apps.get_app_config(label).name, f"apps.{label}")

    def test_legacy_imports_resolve_to_canonical_modules(self):
        modules = (
            ("accounts", "auth_views"),
            ("accounts", "passwordless"),
            ("accounts", "passwordless_api"),
            ("accounts", "google_oidc"),
            ("accounts", "services"),
            ("security", "mfa"),
            ("security", "mfa_views"),
            ("security", "middleware"),
            ("billing", "billing"),
            ("billing", "tasks"),
            ("workspaces", "workspace_views"),
            ("workspaces", "access"),
            ("console", "dashboard"),
        )
        for domain, module in modules:
            with self.subTest(module=module):
                self.assertIs(
                    import_module(f"apps.controlplane.{module}"),
                    import_module(f"apps.{domain}.{module}"),
                )

    def test_legacy_model_labels_are_preserved(self):
        for model in (
            AccountMembership,
            BillingRecord,
            EmailChallenge,
            UserMFA,
            WorkspaceInvitation,
        ):
            with self.subTest(model=model.__name__):
                self.assertEqual(model._meta.app_label, "controlplane")
