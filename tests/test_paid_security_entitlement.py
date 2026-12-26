"""Paid security eligibility and generation fences without fake enterprise contracts."""
from datetime import timedelta

import pytest
from django.utils import timezone

from apps.billing.paid_security import paid_security_entitlement, paid_security_subscription
from apps.controlplane.models import ProjectSubscription
from apps.webhooks.models import Account, Project

pytestmark = pytest.mark.django_db


def paid(account, *, plan="team", provider="direct", environment="production", deadline=None):
    project = Project.objects.create(
        account=account, name=f"{plan} {provider}", slug=f"{plan}-{provider}",
        environment=environment,
    )
    return ProjectSubscription.objects.create(
        project=project, plan_code=plan, provider=provider, status="active",
        current_period_end=deadline,
    )


def test_feature_plan_and_exact_active_scope():
    now = timezone.now()
    team = Account.objects.create(name="Team", slug="paid-security-team")
    flex = Account.objects.create(name="Flex", slug="paid-security-flex")
    free = Account.objects.create(name="Free", slug="paid-security-free")
    manual = Account.objects.create(name="Manual", slug="paid-security-manual")
    invalid = Account.objects.create(name="Invalid", slug="paid-security-invalid")
    team_subscription = paid(team, deadline=now + timedelta(days=30))
    flex_subscription = paid(flex, plan="flex")
    paid(free, plan="free")
    manual_subscription = paid(manual, provider="manual")
    paid(invalid, plan="team", provider="rapidapi", deadline=now + timedelta(days=30))
    paid(invalid, plan="team")  # No proven paid period.
    assert paid_security_entitlement(team.pk, "saml_sso").pk == team_subscription.pk
    assert paid_security_entitlement(team.pk, "mtls").pk == team_subscription.pk
    assert paid_security_entitlement(manual.pk, "saml_sso").pk == manual_subscription.pk
    assert paid_security_entitlement(flex.pk, "mtls").pk == flex_subscription.pk
    assert paid_security_entitlement(flex.pk, "saml_sso") is None
    for account in (free, invalid):
        for feature in ("mtls", "saml_sso", "unknown"):
            assert paid_security_entitlement(account.pk, feature) is None
    assert paid_security_subscription(
        team.pk, {"flex", "team"}, subscription_id=flex_subscription.pk,
    ) is None


def test_bulk_renewal_preserves_continuous_epoch_but_lapse_or_revocation_rotates():
    now = timezone.now()
    account = Account.objects.create(name="Scope", slug="paid-security-scope")
    sub = paid(account, deadline=now + timedelta(days=3))

    def bound():
        return paid_security_entitlement(account.pk, "saml_sso")

    epoch = bound().security_entitlement_epoch
    ProjectSubscription.objects.filter(pk=sub.pk).update(
        current_period_end=now + timedelta(days=33), metadata={"team_period_used": 1},
    )
    assert bound().security_entitlement_epoch == epoch
    # No intervening entitlement read: expiry and subsequent repurchase must
    # invalidate earlier trust even if the final row looks active again.
    ProjectSubscription.objects.filter(pk=sub.pk).update(
        current_period_end=now - timedelta(hours=1),
    )
    ProjectSubscription.objects.filter(pk=sub.pk).update(
        current_period_end=now + timedelta(days=30),
    )
    after_gap = bound().security_entitlement_epoch
    assert after_gap != epoch
    ProjectSubscription.objects.filter(pk=sub.pk).update(status="past_due")
    assert bound() is None
    ProjectSubscription.objects.filter(pk=sub.pk).update(status="active")
    after_revocation = bound().security_entitlement_epoch
    assert after_revocation not in {epoch, after_gap}
    ProjectSubscription.objects.filter(pk=sub.pk).update(plan_code="flex")
    ProjectSubscription.objects.filter(pk=sub.pk).update(plan_code="team")
    assert bound().security_entitlement_epoch != after_revocation


def test_project_workspace_scope_transitions_rotate_and_unbounded_team_denied():
    now = timezone.now()
    account = Account.objects.create(name="Scope", slug="paid-security-scope-other")
    sub = paid(account, deadline=now + timedelta(days=30))

    def bound():
        return paid_security_entitlement(account.pk, "mtls")

    epoch = bound().security_entitlement_epoch
    Project.objects.filter(pk=sub.project_id).update(is_active=False)
    assert bound().security_entitlement_epoch == epoch
    Project.objects.filter(pk=sub.project_id).update(is_active=True)
    assert bound().security_entitlement_epoch == epoch
    foreign = Account.objects.create(name="Foreign", slug="paid-security-foreign")
    Project.objects.filter(pk=sub.project_id).update(account=foreign)
    assert bound() is None
    assert paid_security_entitlement(foreign.pk, "mtls").pk == sub.pk
    Project.objects.filter(pk=sub.project_id).update(account=account)
    project_epoch = bound().security_entitlement_epoch
    assert project_epoch != epoch
    Account.objects.filter(pk=account.pk).update(is_active=False)
    assert bound() is None
    Account.objects.filter(pk=account.pk).update(is_active=True)
    assert bound().security_entitlement_epoch != project_epoch
    account_epoch = bound().security_entitlement_epoch
    ProjectSubscription.objects.filter(pk=sub.pk).update(current_period_end=None)
    assert bound() is None
    ProjectSubscription.objects.filter(pk=sub.pk).update(
        current_period_end=now + timedelta(days=30),
    )
    assert bound().security_entitlement_epoch != account_epoch


@pytest.mark.django_db(transaction=True)
def test_blocked_renewal_crossing_paid_expiry_rotates_epoch_on_postgres():
    """A statement started before expiry might only update after its row lock releases."""
    import time
    from concurrent.futures import ThreadPoolExecutor
    from queue import Queue

    from django.db import close_old_connections, connection, connections, transaction

    if connection.vendor != "postgresql":
        pytest.skip("Requires PostgreSQL concurrent row-lock semantics.")
    account = Account.objects.create(name="Renewal race", slug="paid-security-renewal-race")
    deadline = timezone.now() + timedelta(seconds=5)
    subscription = paid(account, deadline=deadline)
    initial = paid_security_entitlement(account.pk, "saml_sso").security_entitlement_epoch
    backend_pid = Queue()

    def renew():
        close_old_connections()
        try:
            with connection.cursor() as cursor:
                cursor.execute("SELECT pg_backend_pid()")
                backend_pid.put(cursor.fetchone()[0])
            return ProjectSubscription.objects.filter(pk=subscription.pk).update(
                current_period_end=deadline + timedelta(days=30),
            )
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=1) as pool:
        with transaction.atomic():
            ProjectSubscription.objects.select_for_update().get(pk=subscription.pk)
            future = pool.submit(renew)
            pid = backend_pid.get(timeout=3)
            # Prove the contender really started its update before the old
            # deadline and is waiting on this exact lock.
            stop_wait_at = time.monotonic() + 3
            with connection.cursor() as cursor:
                while time.monotonic() < stop_wait_at:
                    cursor.execute("SELECT cardinality(pg_blocking_pids(%s)) > 0", (pid,))
                    if cursor.fetchone()[0]:
                        break
                    time.sleep(0.03)
                else:
                    pytest.fail("Renewal did not block on the subscription row.")
            assert timezone.now() < deadline
            assert not future.done()
            time.sleep(max(0, (deadline - timezone.now()).total_seconds()) + 0.05)
        # Release the lock only after paid access actually lapsed.
        assert future.result(timeout=10) == 1
    renewed = paid_security_entitlement(account.pk, "saml_sso")
    assert renewed is not None
    assert renewed.security_entitlement_epoch != initial
