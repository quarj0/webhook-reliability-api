"""Disposable bridge smoke; never invoke on production DB, never call PSP."""

import hashlib
import hmac
import json
import os
import time
import uuid
from datetime import timedelta
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.db import connection
from django.test import Client, override_settings
from django.utils import timezone

from apps.billing.purchase_terms import snapshot_purchase_terms
from apps.billing.refunds import reconcile_paystack_refund
from apps.billing.views import _plan_catalog
from apps.controlplane.models import (
    AccountMembership,
    BillingRecord,
    BillingRefund,
    ControlToken,
    ProjectSubscription,
    UserMFA,
)
from apps.ingress.models import EventRoute, IncomingReceipt, IncomingSource
from apps.webhooks.models import Account, APIKey, Endpoint, Project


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
with connection.cursor() as cur:
    cur.execute("SELECT current_database(), current_setting('server_version_num')")
    database, version = cur.fetchone()
    assert database == "r2_legacy_synthetic"
    assert connection.connection.info.hostaddr == "127.0.0.1"

tag = uuid.uuid4().hex[:14]
u = get_user_model().objects.create_user(username="fixture-" + tag, email=tag + "@fixture.invalid")
a = Account.objects.create(name="Private rehearsal " + tag, slug="rehearsal-" + tag)
p = Project.objects.create(account=a, name="Sink " + tag, slug="sink", monthly_event_quota=100)
AccountMembership.objects.create(account=a, user=u, role="owner")
enrollment = UserMFA.objects.create(
    user=u, encrypted_secret="synthetic-local-only", confirmed_at=timezone.now()
)
control, token = ControlToken.issue(
    user=u,
    name="Private rehearsal",
    expires_at=timezone.now() + timedelta(hours=1),
    mfa_verified=True,
)
key, raw = APIKey.issue(project=p, name="Private rehearsal")
endpoint = Endpoint.objects.create(
    project=p, name="Private no-delivery sink", url="https://receiver.invalid/"
)
sub = ProjectSubscription.objects.create(
    project=p, provider="direct", plan_code="flex", status="active", metadata={"flex_credits": 100}
)
source = IncomingSource.objects.create(
    project=p,
    name="Private synthetic source",
    provider="custom",
    signing_secret="fixture-signing-secret",
)
EventRoute.objects.create(source=source, endpoint=endpoint, event_pattern="fixture.event")
client = Client()
data = json.dumps(
    {"event_type": "fixture.event", "endpoint": str(endpoint.pk), "payload": {"test": tag}}
)
with (
    patch("apps.webhooks.views.deliver_event.delay") as delivery,
    override_settings(WEBHOOK_INGRESS_ENABLED=True),
):
    first = client.post(
        "/api/v1/events/",
        data,
        content_type="application/json",
        secure=True,
        HTTP_AUTHORIZATION="Bearer " + raw,
        HTTP_IDEMPOTENCY_KEY="fixture-" + tag,
    )
    second = client.post(
        "/api/v1/events/",
        data,
        content_type="application/json",
        secure=True,
        HTTP_AUTHORIZATION="Bearer " + raw,
        HTTP_IDEMPOTENCY_KEY="fixture-" + tag,
    )
    assert (first.status_code, second.status_code) == (201, 200), (
        first.status_code,
        second.status_code,
    )
    assert delivery.call_count == 1
body = json.dumps({"id": tag, "type": "fixture.event", "test": tag}).encode()
stamp = str(int(time.time()))
sig = (
    "sha256="
    + hmac.new(b"fixture-signing-secret", stamp.encode() + b"." + body, hashlib.sha256).hexdigest()
)
with (
    patch("apps.ingress.views.deliver_event.delay") as delivery,
    override_settings(WEBHOOK_INGRESS_ENABLED=True),
):
    path = f"/ingest/v1/{source.pk}/"
    first = client.post(
        path,
        body,
        content_type="application/json",
        secure=True,
        HTTP_X_WEBHOOK_TIMESTAMP=stamp,
        HTTP_X_WEBHOOK_SIGNATURE=sig,
    )
    second = client.post(
        path,
        body,
        content_type="application/json",
        secure=True,
        HTTP_X_WEBHOOK_TIMESTAMP=stamp,
        HTTP_X_WEBHOOK_SIGNATURE=sig,
    )
    invalid = client.post(
        path,
        body,
        content_type="application/json",
        secure=True,
        HTTP_X_WEBHOOK_TIMESTAMP=stamp,
        HTTP_X_WEBHOOK_SIGNATURE="sha256=invalid",
    )
    assert (
        first.status_code in (200, 201) and second.status_code == 200 and invalid.status_code == 401
    ), (first.status_code, second.status_code, invalid.status_code)
    assert delivery.call_count == 1 and IncomingReceipt.objects.filter(source=source).count() == 1
sub.refresh_from_db()
assert sub.metadata["flex_credits"] == 98
print(
    "PASS: Legacy v1 send/retry and signed v1 callback/duplicate/invalid; "
    "exactly two charged fixture events and no real dispatch"
)
plan = _plan_catalog()["flex"]


def payment():
    return BillingRecord.objects.create(
        subscription=sub,
        provider="direct",
        external_id="whr_fixture_" + uuid.uuid4().hex,
        plan_code="flex",
        amount_minor=plan["amount_minor"],
        currency=plan["currency"],
        status="unverified",
        purchase_terms=snapshot_purchase_terms(plan),
        occurred_at=timezone.now(),
    )


def provider(r):
    return {
        "reference": r.external_id,
        "amount": r.amount_minor,
        "currency": r.currency,
        "status": "success",
        "id": 341,
    }


def verify(r, path=f"/control/v1/projects/{p.pk}/billing/verify/"):
    return client.post(
        path,
        {"reference": r.external_id},
        content_type="application/json",
        secure=True,
        HTTP_AUTHORIZATION="Bearer " + token,
    )


r = payment()
with patch("apps.billing.views._paystack", return_value=provider(r)) as psp:
    first, second = verify(r), verify(r)
    assert (
        first.status_code == second.status_code == 200
        and first.json()["status"] == "succeeded"
        and second.json()["status"] == "already"
        and psp.call_count == 1
    )
sub.refresh_from_db()
assert sub.metadata["flex_credits"] == 98 + plan["credits_per_purchase"]
foreign_account = Account.objects.create(name="Foreign " + tag, slug="foreign-" + tag)
foreign = Project.objects.create(account=foreign_account, name="Foreign " + tag, slug="foreign")
with patch("apps.billing.views._paystack") as psp:
    deny = verify(r, f"/control/v1/projects/{foreign.pk}/billing/verify/")
    assert deny.status_code == 404 and psp.call_count == 0
refunded = payment()
record_id = int(uuid.uuid4().hex[:9], 16)
refund = {
    "id": record_id,
    "transaction": 341,
    "amount": refunded.amount_minor,
    "currency": refunded.currency,
    "reference": "fixture",
    "status": "processed",
}
with patch("apps.billing.views._paystack", side_effect=[provider(refunded), [refund]]):
    result = reconcile_paystack_refund(
        reference=refunded.external_id,
        refund_reference="fixture",
        amount_minor=refunded.amount_minor,
        currency=refunded.currency,
    )
refunded.refresh_from_db()
assert (
    result == "processed"
    and refunded.status == "refunded"
    and BillingRefund.objects.filter(
        billing_record=refunded, provider_refund_id=str(record_id)
    ).count()
    == 1
)
with patch("apps.billing.views._paystack") as psp:
    late = verify(refunded)
    assert late.status_code == 200 and late.json()["status"] == "refunded" and psp.call_count == 0
pending = payment()
client.force_login(u)
session = client.session
session["auth_mfa_verified_user_id"] = str(u.pk)
session["auth_mfa_verified_enrollment"] = enrollment.confirmed_at.isoformat()
session.save()
with (
    override_settings(PAYSTACK_SECRET_KEY="synthetic-only"),
    patch("apps.billing.views._paystack") as psp,
):
    page = client.get(f"/app/projects/{p.pk}/billing/", secure=True)
    assert page.status_code == 200 and psp.call_count == 0
    html = page.content.decode()
    start = html.index(pending.external_id)
    row = html[start : html.index("</tr>", start)]
    assert "Verify with Paystack" in row
    assert "Awaiting provider verification" in row or (
        os.environ.get("R2_CANDIDATE_LABEL") == "1" and "Unverified" in row
    )
print(
    "PASS: Legacy auth/MFA, scoped checkout verification, refund-before-charge protection, "
    "pending UI and no real PSP"
)
