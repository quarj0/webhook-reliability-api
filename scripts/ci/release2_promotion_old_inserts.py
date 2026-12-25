"""Old ORM insert compatibility after composed candidate schema upgrade.

Execute from the exact historical legacy application checkout, never against
live services. The companion verify action runs under the composed candidate.
"""
import os
import sys
from datetime import date, timedelta
from urllib.parse import urlsplit


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def main():
    require(len(sys.argv) == 2 and sys.argv[1] in ("insert", "verify")
            and os.environ.get("RUNNER_ENVIRONMENT") == "github-hosted",
            "Require the disposable hosted fixture")
    uri = urlsplit(os.environ["DATABASE_URL"])
    require(uri.scheme == "postgresql" and uri.hostname == "127.0.0.1"
            and uri.username == "ci" and uri.path == "/hookstride_promotion_fixture"
            and uri.password == "disposable-release2-promotion-fixture"
            and uri.port and not uri.query and not uri.fragment
            and not any(key.startswith("PG") for key in os.environ),
            "Refusing database outside disposable PostgreSQL fixture")

    import django
    django.setup()
    from django.contrib.auth import get_user_model
    from django.db import connection, transaction
    from django.utils import timezone

    from apps.alerts.models import FailureAlertPreference, FailureAlertRateWindow
    from apps.controlplane.models import (
        AccountMembership,
        BillingRecord,
        ControlToken,
        ProjectSubscription,
        UserMFA,
    )
    from apps.ingress.models import IncomingSource
    from apps.webhooks.models import Account, Endpoint, Project, UsageMonthly

    require(connection.vendor == "postgresql" and connection.settings_dict["HOST"] == "127.0.0.1"
            and connection.settings_dict["NAME"] == "hookstride_promotion_fixture"
            and connection.settings_dict["USER"] == "ci"
            and str(connection.settings_dict["PORT"]) == str(uri.port),
            "Unexpected database connection settings")
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT current_database(), current_user, current_setting('server_version_num')::int,"
            "rolsuper, rolcreaterole FROM pg_roles WHERE rolname=current_user"
        )
        require(cursor.fetchone() == (
            "hookstride_promotion_fixture", "ci", 180007, False, False,
        ), "Wrong disposable database, role, or PostgreSQL version")

    with transaction.atomic():
        if sys.argv[1] == "insert":
            account = Account.objects.create(name="Legacy client", slug="legacy-client")
            project = Project.objects.create(account=account, name="Legacy", slug="legacy-client")
            user = get_user_model().objects.create_user(
                username="legacy-client", email="legacy@fixture.invalid")
            AccountMembership.objects.create(account=account, user=user, role="owner")
            subscription = ProjectSubscription.objects.create(
                project=project, provider="direct", plan_code="flex", status="active", metadata={})
            Endpoint.objects.create(project=project, name="Legacy receiver",
                                    url="https://example.invalid/hook")
            ControlToken.issue(user=user, name="Old client",
                               expires_at=timezone.now() + timedelta(hours=1), mfa_verified=True)
            UserMFA.objects.create(user=user, encrypted_secret="synthetic-local-only")
            BillingRecord.objects.create(
                subscription=subscription, provider="direct", external_id="legacy-new-record",
                plan_code="flex", amount_minor=100, currency="GHS", status="pending",
                occurred_at=timezone.now())
            UsageMonthly.objects.create(project=project, period_start=date(2027, 1, 1))
            IncomingSource.objects.create(project=project, name="Legacy source",
                                          provider="custom", signing_secret="synthetic-legacy-key")
            FailureAlertPreference.objects.create(project=project, owner=user, enabled=True)
            FailureAlertRateWindow.objects.create(project=project, window_start=timezone.now())
        else:
            project = Project.objects.get(account__slug="legacy-client", slug="legacy-client")
            user = get_user_model().objects.get(username="legacy-client")
            token = ControlToken.objects.get(user=user, name="Old client")
            mfa = UserMFA.objects.get(user=user)
            bill = BillingRecord.objects.get(external_id="legacy-new-record")
            quota = UsageMonthly.objects.get(project=project, period_start=date(2027, 1, 1))
            source = IncomingSource.objects.get(project=project, name="Legacy source")
            alert = FailureAlertPreference.objects.get(project=project)
            window = FailureAlertRateWindow.objects.get(project=project)
            require(token.dashboard_without_mfa is False and mfa.enrollment_deferred is False,
                    "Legacy token/MFA overlap changed")
            require(bill.status == "pending" and bill.provider_status == ""
                    and bill.unissued_checkout_identity == ""
                    and bill.team_allowance_window == "calendar_month",
                    "Historical billing defaults or status changed")
            require(quota.go_events_ingested == 0 and source.go_managed is False,
                    "Legacy quota/ingress scope moved to Go")
            require(source.get_signing_secret() == "synthetic-legacy-key"
                    and bool(Endpoint.objects.get(project=project).signing_secret),
                    "Legacy insert signing credentials unavailable")
            require(alert.go_last_sequence == 0 and not alert.go_history_gap
                    and window.paid_reserved_count == 0 and not window.test_reserved,
                    "Legacy alert defaults changed")
    print(f"PASS {sys.argv[1]}: actual legacy client token/MFA, checkout without PSP, "
          "quota, source, receiver and alert inserts; no dispatch or provider calls")


if __name__ == "__main__":
    main()
