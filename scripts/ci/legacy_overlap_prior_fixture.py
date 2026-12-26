import os
from datetime import date, timedelta

from django.contrib.auth import get_user_model
from django.db import IntegrityError, connection, transaction
from django.utils import timezone

from apps.alerts.models import FailureAlertPreference, FailureAlertRateWindow
from apps.controlplane.models import (
    AccountMembership,
    BillingRecord,
    ControlToken,
    ExternalConsumerIdentity,
    ProjectSubscription,
    UserMFA,
)
from apps.ingress.models import IncomingSource
from apps.webhooks.models import Account, Endpoint, Project, UsageMonthly


def require_loopback_fixture():
    """Refuse before opening a database connection; do not echo its settings."""
    cfg = connection.settings_dict
    port = str(cfg.get("PORT", ""))
    if not (
        __debug__
        and os.environ.get("R2_LOCAL_SYNTHETIC") == "1"
        and cfg.get("ENGINE") == "django.db.backends.postgresql"
        and cfg.get("NAME") == "r2_legacy_synthetic"
        and cfg.get("USER") == "fixture"
        and cfg.get("HOST") == "127.0.0.1"
        and cfg.get("OPTIONS") == {"sslmode": "disable"}
        and port == os.environ.get("R2_LEGACY_FIXTURE_PORT")
        and port.isascii() and port.isdecimal() and 1024 < int(port) <= 65535
        and not any(key.startswith("PG") for key in os.environ)
    ):
        raise RuntimeError("Run only against the explicitly bound disposable loopback fixture")


require_loopback_fixture()
with connection.cursor() as cursor:
    cursor.execute("SELECT current_database(), current_user")
    assert cursor.fetchone() == ("r2_legacy_synthetic", "fixture")
    assert connection.connection.info.hostaddr == "127.0.0.1"
phase = os.environ["R2_PHASE"]
p = Project.objects.filter(slug="sample").first()
if phase == "seed":
    a = Account.objects.create(name="R2", slug="synthetic")
    p = Project.objects.create(account=a, name="Sample", slug="sample")
u, _ = get_user_model().objects.get_or_create(
    username=phase, defaults={"email": phase + "@fixture.invalid"}
)
AccountMembership.objects.get_or_create(account=p.account, user=u, defaults={"role": "owner"})
sub, _ = ProjectSubscription.objects.get_or_create(
    project=p,
    defaults={"provider": "direct", "plan_code": "flex", "status": "active", "metadata": {}},
)
if phase == "seed":
    endpoint = Endpoint.objects.create(project=p, name="Sink", url="https://receiver.invalid/")
else:
    endpoint = Endpoint.objects.get(project=p, name="Sink")
rows = {
    "auth token create": lambda: ControlToken.issue(
        user=u, name="R2", expires_at=timezone.now() + timedelta(hours=1), mfa_verified=True
    ),
    "MFA enrollment row": lambda: UserMFA.objects.create(user=u, encrypted_secret="synthetic"),
    "billing checkout record (no PSP)": lambda: BillingRecord.objects.create(
        subscription=sub,
        provider="direct",
        external_id="r2-" + phase,
        plan_code="flex",
        amount_minor=100,
        currency="GHS",
        status="pending",
        occurred_at=timezone.now(),
    ),
    "new quota period row": lambda: UsageMonthly.objects.create(
        project=p, period_start=date(2027, {"seed": 1, "after": 2, "bridge": 3}[phase], 1)
    ),
    "inbound source create": lambda: IncomingSource.objects.create(
        project=p, name="Source " + phase, provider="custom", signing_secret="synthetic-r2-fixture"
    ),
    "failure alert opt-in": lambda: FailureAlertPreference.objects.create(
        project=Project.objects.create(
            account=p.account, name="Alert " + phase, slug="alert-" + phase
        ),
        owner=u,
        enabled=True,
    ),
    "alert rate window": lambda: FailureAlertRateWindow.objects.create(
        project=p, window_start=timezone.now()
    ),
}
failures = []
for name, op in rows.items():
    try:
        with transaction.atomic():
            op()
        print(f"LEGACY {phase}: {name} PASS")
    except IntegrityError as e:
        diag = e.__cause__.diag
        print(
            f"LEGACY {phase}: {name} FAIL {e.__cause__.sqlstate} "
            f"{diag.table_name}.{diag.column_name}"
        )
        failures.append(name)
    except Exception as e:
        print(f"LEGACY {phase}: {name} FAIL {type(e).__name__}")
        failures.append(name)
assert not failures, failures
if phase == "seed":
    ExternalConsumerIdentity.objects.create(
        provider="rapidapi", external_id="synthetic-legacy-only", project=p
    )
else:
    print(
        "LEGACY pending status seeded=",
        BillingRecord.objects.get(provider="direct", external_id="r2-seed").status,
    )
    print(
        "LEGACY marketplace identity visible=",
        ExternalConsumerIdentity.objects.filter(external_id="synthetic-legacy-only").exists(),
    )

    assert (
        BillingRecord.objects.get(provider="direct", external_id="r2-seed").status == "unverified"
    )
    assert not ExternalConsumerIdentity.objects.filter(external_id="synthetic-legacy-only").exists()
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT count(*) FROM controlplane_retired_consumer_identity WHERE external_id = %s",
            ["synthetic-legacy-only"],
        )
        assert cursor.fetchone() == (1,)
