"""Opt-in Team renewal using a verified, encrypted Paystack authorization.

One durable payment reference per expiry. Uncertain outcomes are verified,
never charged again automatically. A disabled renewal cannot be re-enabled
by a late checkout callback.
"""
import hashlib
import hmac
import json
from datetime import timedelta

from cryptography.fernet import Fernet, InvalidToken
from django.conf import settings
from django.db import transaction
from django.db.models import Exists, F, OuterRef, Q
from django.utils import timezone

from apps.billing.purchase_terms import snapshot_plan
from apps.billing.team_periods import period_bounds
from apps.billing.workspace_entitlements import active_paid_subscriptions, lock_workspace
from apps.controlplane.models import AccountMembership, BillingRecord, ProjectSubscription

PREFIX = "whr_renew_"


def checkout_integration_identity():
    """Compare configuration without persisting a raw Paystack key."""
    key = settings.PAYSTACK_SECRET_KEY
    if not key:
        return ""
    return hmac.new(
        settings.SECRET_KEY.encode(),
        b"paystack-checkout-v1:" + key.encode(),
        hashlib.sha256,
    ).hexdigest()


def note_unissued_checkout(reference, identity):
    """Only called when the initialization path never returned a checkout URL."""
    if identity and not reference.startswith(PREFIX):
        BillingRecord.objects.filter(
            provider=BillingRecord.Provider.DIRECT,
            external_id=reference, status=BillingRecord.Status.UNVERIFIED,
            provider_status="",
        ).update(unissued_checkout_identity=identity)


def note_absent_checkout(reference, identity):
    """A delayed, explicit same-integration absence is not a payment failure."""
    if not identity or reference.startswith(PREFIX):
        return
    with transaction.atomic():
        record = BillingRecord.objects.select_for_update().filter(
            provider=BillingRecord.Provider.DIRECT, external_id=reference,
            status=BillingRecord.Status.UNVERIFIED, provider_status="",
            unissued_checkout_identity=identity,
            created_at__lte=timezone.now() - timedelta(hours=1),
        ).first()
        if record is not None and identity == checkout_integration_identity():
            lock_workspace(record.subscription.project.account_id)
            record.checkout_absent_at = timezone.now()
            record.save(update_fields=["checkout_absent_at"])
            sub = ProjectSubscription.objects.select_for_update().get(pk=record.subscription_id)
            if (sub.metadata or {}).get("renewal_reference") == reference:
                metadata = dict(sub.metadata)
                metadata.pop("renewal_reference", None)
                metadata.pop("renewal_consent", None)
                sub.metadata = metadata
                sub.save(update_fields=["metadata", "updated_at"])


def _unresolved_event_payment_records():
    records = BillingRecord.objects.filter(
        status__in=[BillingRecord.Status.UNVERIFIED, BillingRecord.Status.PENDING],
    )
    # Notification packs are independent of the event-plan renewal entitlement.
    records = records.exclude(plan_code="notification_credits")
    identity = checkout_integration_identity()
    if identity:
        records = records.exclude(
            Q(checkout_absent_at__isnull=False, unissued_checkout_identity=identity,
              provider_status="")
            & ~Q(external_id__startswith=PREFIX)
        )
    return records


def unresolved_event_payments(subscription):
    return _unresolved_event_payment_records().filter(subscription_id=subscription.pk)


def unresolved_payments_block_renewal(subscription):
    return unresolved_event_payments(subscription).exists()


def cipher():
    key = getattr(settings, "PAYSTACK_RENEWAL_ENCRYPTION_KEY", "")
    if not key:
        return None
    try:
        return Fernet(key.encode("ascii"))
    except (ValueError, UnicodeError):
        return None


def renewal_available():
    return bool(settings.PAYSTACK_SECRET_KEY and cipher())


def seal(value):
    return cipher().encrypt(json.dumps(value).encode()).decode()


def unseal(value):
    try:
        return json.loads(cipher().decrypt(value.encode()))
    except (InvalidToken, ValueError, TypeError, AttributeError):
        return None


def clear_renewal(subscription):
    metadata = dict(subscription.metadata or {})
    for key in ("renewal_token", "renewal_consent", "renewal_reference"):
        metadata.pop(key, None)
    subscription.metadata = metadata


def cancel_renewal(project):
    with transaction.atomic():
        lock_workspace(project.account_id)
        sub = ProjectSubscription.objects.select_for_update().get(project=project)
        clear_renewal(sub)
        sub.save(update_fields=["metadata", "updated_at"])


def _workspace_team_renewals(account_id):
    return ProjectSubscription.objects.filter(
        project__account_id=account_id,
    ).filter(
        Q(
            provider=ProjectSubscription.Provider.DIRECT,
            plan_code="team",
            metadata__has_key="renewal_token",
        )
        # The Team checkout can still be unpaid and the current plan can be Free.
        | Q(metadata__has_key="renewal_reference")
    )


def workspace_team_change(account_id):
    paid = tuple(active_paid_subscriptions(account_id))
    team = [row for row in paid if row.plan_code == "team"]
    ends = [row.current_period_end for row in team]
    renewals = _workspace_team_renewals(account_id)
    change = {
        "active": bool(team),
        "paid_until": max(ends) if ends and all(ends) else None,
        "renewal_configured": renewals.exists(),
        "renewal_enabled": renewals.filter(
            provider=ProjectSubscription.Provider.DIRECT, plan_code="team",
            metadata__has_key="renewal_token",
        ).exclude(metadata__renewal_token="").exclude(metadata__renewal_token=None).exists(),
        "renewal_consent_pending": renewals.filter(metadata__has_key="renewal_reference").exists(),
        "payment_pending": BillingRecord.objects.filter(
            subscription__project__account_id=account_id,
            plan_code="team",
            status__in=[BillingRecord.Status.UNVERIFIED, BillingRecord.Status.PENDING],
        ).exists(),
        "next_plan": "flex" if any(row.plan_code == "flex" for row in paid) else "free",
    }

    # Consent belongs to the workspace. A later Team purchase on a sibling
    # project supersedes the old prompt even after that purchase expires.
    if not (team or change["renewal_configured"] or change["payment_pending"]):
        requote = BillingRecord.objects.filter(
            subscription__project__environment="production",
            subscription__project__account_id=account_id,
            plan_code="team",
            status=BillingRecord.Status.SUCCEEDED,
        ).order_by("-occurred_at", "-created_at", "-pk").values_list(
            "subscription__metadata__usd_requote", flat=True,
        ).first()
        if requote is True:
            change["renewal_price_changed"] = True
    return change


def cancel_workspace_team_renewal(account_id):
    """Stop future renewals without changing paid periods, credits or payment records."""
    with transaction.atomic():
        lock_workspace(account_id)
        subscriptions = _workspace_team_renewals(account_id).select_for_update().order_by("pk")
        for subscription in subscriptions:
            clear_renewal(subscription)
            subscription.save(update_fields=["metadata", "updated_at"])
        return workspace_team_change(account_id)


def pending_renewal(subscription):
    return subscription.billing_records.filter(
        external_id__startswith=PREFIX,
        status__in=[BillingRecord.Status.UNVERIFIED, BillingRecord.Status.PENDING],
    ).exists()


def reserve_checkout(
    project, user, *, reference, plan_code, plan, auto_renew=False, usd_consent=None,
):
    """Serialize manual checkout reservation with the renewal scheduler."""
    from rest_framework.exceptions import ValidationError

    with transaction.atomic():
        lock_workspace(project.account_id)
        sub = ProjectSubscription.objects.select_for_update().get(project=project)
        if settings.HOOKSTRIDE_BILLING_RESERVATIONS_PAUSED:
            raise ValidationError("New purchases are temporarily unavailable.")
        if (
            plan_code == "team" and sub.plan_code == "team"
            and sub.current_period_end and sub.current_period_end > timezone.now()
            and sub.project.monthly_event_quota != plan["monthly_event_quota"]
        ):
            raise ValidationError(
                "The new Team allowance is available after your current pass ends."
            )
        if _unresolved_event_payment_records().filter(
            subscription__project__account_id=project.account_id,
            usdcheckoutquote__plan_code="custom",
        ).exists():
            raise ValidationError("Resolve the pending Custom checkout first.")
        if pending_renewal(sub):
            raise ValidationError("An automatic renewal payment is awaiting verification.")
        if plan_code == "team":
            outstanding = unresolved_event_payments(sub).filter(plan_code="team")
            for previous in outstanding.values_list("reserved_plan", flat=True).iterator():
                if (
                    not isinstance(previous, dict)
                    or previous.get("monthly_event_quota") != plan["monthly_event_quota"]
                ):
                    raise ValidationError(
                        "Resolve the existing Team payment before changing allowance."
                    )
        if auto_renew and (plan_code != "team" or not renewal_available()):
            raise ValidationError("Automatic renewal is unavailable for this checkout.")
        record = BillingRecord.objects.create(
            subscription=sub, provider=BillingRecord.Provider.DIRECT,
            external_id=reference, plan_code=plan_code, amount_minor=plan["amount_minor"],
            currency=plan["currency"], status=BillingRecord.Status.UNVERIFIED,
            occurred_at=timezone.now(),
            reserved_plan=snapshot_plan(plan),
            team_allowance_window=(
                "calendar_month" if sub.plan_code == "team"
                and sub.current_period_end and sub.current_period_end > timezone.now()
                and (period_bounds(sub, timezone.now()) is None
                     or (sub.metadata or {}).get("team_calendar_from"))
                else "prepaid_period" if plan_code == "team" else "calendar_month"
            ),
        )
        if auto_renew:
            consent = {"owner_id": str(user.pk), "email": user.email}
            if usd_consent:
                consent["usd_minor"], consent["integration"] = usd_consent
            sub.metadata = {
                **sub.metadata, "renewal_reference": reference,
                "renewal_consent": seal(consent),
            }
            sub.save(update_fields=["metadata", "updated_at"])
        return record


def still_owner(subscription, owner_id, email):
    return AccountMembership.objects.filter(
        account_id=subscription.project.account_id, user_id=owner_id,
        user__email__iexact=email, user__is_active=True, is_active=True,
        role=AccountMembership.Role.OWNER,
    ).exists()


def apply_verified_consent(subscription, record, payment, plan):
    """Called only after verified success, inside settlement's workspace lock."""
    subscription.metadata = dict(subscription.metadata or {})
    subscription.metadata.pop("usd_requote", None)
    if record.plan_code != "team":
        clear_renewal(subscription)
        return
    metadata = dict(subscription.metadata or {})
    if metadata.get("renewal_reference") != record.external_id:
        return
    consent = unseal(metadata.pop("renewal_consent", ""))
    metadata.pop("renewal_reference", None)
    metadata.pop("renewal_token", None)
    auth = payment.get("authorization") or {}
    customer = payment.get("customer") or {}
    if (
        renewal_available() and isinstance(consent, dict)
        and isinstance(auth, dict) and isinstance(customer, dict)
        and auth.get("channel") == "card" and auth.get("reusable") is True
        and isinstance(auth.get("authorization_code"), str)
        and auth["authorization_code"].startswith("AUTH_")
        and customer.get("email") == consent.get("email")
        and still_owner(subscription, consent["owner_id"], consent["email"])
    ):
        metadata["renewal_token"] = seal({
            **consent, "authorization_code": auth["authorization_code"],
            "amount_minor": record.amount_minor, "currency": record.currency,
            "monthly_event_quota": plan["monthly_event_quota"],
        })
    subscription.metadata = metadata


def reserve_renewal(subscription_id):
    """Reserve one charge; return its payload only to the reserving worker."""
    from apps.billing.views import _plan_catalog

    initial = ProjectSubscription.objects.select_related("project").get(pk=subscription_id)
    # Fetch FX outside the workspace lock. Recheck consent and terms under lock.
    initial_token = (initial.metadata or {}).get("renewal_token", "")
    original = unseal(initial_token) if renewal_available() else None
    observation = None
    if isinstance(original, dict) and "usd_minor" in original:
        from . import usd_checkout_api as usd
        if (not usd.usd_checkout_scope()
                or original.get("integration") != checkout_integration_identity()):
            return None
        try:
            observation = usd.observed_rate()
        except ValueError:
            return None
    with transaction.atomic():
        lock_workspace(initial.project.account_id)
        sub = (ProjectSubscription.objects.select_for_update()
               .select_related("project").get(pk=subscription_id))
        end = sub.current_period_end
        if settings.HOOKSTRIDE_BILLING_RESERVATIONS_PAUSED:
            return None
        if (
            sub.plan_code != "team" or sub.provider != ProjectSubscription.Provider.DIRECT
            or sub.status not in (
                ProjectSubscription.Status.ACTIVE, ProjectSubscription.Status.PAST_DUE,
            )
            or not sub.project.is_active or not sub.project.account.is_active
            or not end or end > timezone.now() or not renewal_available()
        ):
            return None
        consent = unseal((sub.metadata or {}).get("renewal_token", ""))
        if not isinstance(consent, dict):
            clear_renewal(sub)
            sub.save(update_fields=["metadata", "updated_at"])
            return None
        if (sub.metadata or {}).get("renewal_token") != initial_token:
            return None
        if "usd_minor" in consent:
            if observation is None:
                return None
            plans, offers = usd._catalog()
            offer = next((item for item in offers if item.plan_code == "team"), None)
            if not offer:
                return None
            try:
                settlement = usd.quote_offer(offer, observation, now=timezone.now())
            except ValueError:
                return None
            plan = usd._terms(plans, offer, settlement.amount_minor)
            if (offer.list_amount_minor != consent["usd_minor"]
                    or settlement.amount_minor != consent.get("amount_minor")):
                clear_renewal(sub)
                sub.metadata["usd_requote"] = True
                sub.save(update_fields=["metadata", "updated_at"])
                return None
        else:
            plan = _plan_catalog().get("team")
        # A pre-snapshot consent predates the quota field. The expiry task
        # preserves the purchased quota before resetting the operational one.
        metadata = sub.metadata or {}
        missing = object()
        purchased = consent.get("monthly_event_quota", missing)
        if purchased is missing:
            purchased = metadata.get("team_purchased_quota", missing)
        if purchased is missing and sub.status == ProjectSubscription.Status.ACTIVE:
            purchased = sub.project.monthly_event_quota
        # Already-expired legacy rows with no trustworthy quota need fresh consent.
        if (
            not plan or consent.get("amount_minor") != plan["amount_minor"]
            or consent.get("currency") != plan["currency"]
            or purchased is missing or purchased != plan["monthly_event_quota"]
            or not still_owner(sub, consent["owner_id"], consent["email"])
        ):
            clear_renewal(sub)
            sub.save(update_fields=["metadata", "updated_at"])
            return None
        # Do not race an existing manual checkout or uncertain prior charge.
        if unresolved_payments_block_renewal(sub):
            return None
        reference = PREFIX + hashlib.sha256(f"{sub.pk}:{end.isoformat()}".encode()).hexdigest()[:40]
        if sub.billing_records.filter(external_id=reference).exists():
            return None
        BillingRecord.objects.create(
            subscription=sub, provider=BillingRecord.Provider.DIRECT,
            external_id=reference, plan_code="team", amount_minor=plan["amount_minor"],
            currency=plan["currency"], status=BillingRecord.Status.UNVERIFIED,
            occurred_at=timezone.now(),
            reserved_plan=snapshot_plan(plan),
            team_allowance_window=(
                "prepaid_period" if (sub.metadata or {}).get("team_period_start")
                and not (sub.metadata or {}).get("team_calendar_from")
                else "calendar_month"
            ),
        )
        return {
            "reference": reference, "email": consent["email"],
            "authorization_code": consent["authorization_code"],
            "amount": str(plan["amount_minor"]), "currency": plan["currency"],
        }


def run_renewals():
    from apps.billing.views import _paystack, _reconcile_verified_payment

    if not settings.PAYSTACK_SECRET_KEY:
        return 0
    now = timezone.now()
    pending = BillingRecord.objects.filter(
        provider=BillingRecord.Provider.DIRECT,
        external_id__startswith=PREFIX,
        status__in=[BillingRecord.Status.UNVERIFIED, BillingRecord.Status.PENDING],
    ).filter(Q(next_verification_at__isnull=True) | Q(next_verification_at__lte=now))
    # Rotate verify-only work independently of new reservations. Claim before
    # network I/O; a failed verification must not monopolize the first batch.
    rows = list(pending.order_by(
        F("next_verification_at").asc(nulls_first=True), "created_at", "pk",
    ).values_list("pk", "external_id")[:100])
    for pk, reference in rows:
        if not pending.filter(pk=pk).update(
            next_verification_at=timezone.now() + timedelta(minutes=5),
        ):
            continue
        try:
            _reconcile_verified_payment(reference)
        except ValueError:
            continue
    if not renewal_available() or settings.HOOKSTRIDE_BILLING_RESERVATIONS_PAUSED:
        return 0
    cutoff = timezone.now()
    unresolved = _unresolved_event_payment_records().filter(subscription_id=OuterRef("pk"))
    due = ProjectSubscription.objects.filter(
        provider=ProjectSubscription.Provider.DIRECT, plan_code="team",
        status__in=[ProjectSubscription.Status.ACTIVE, ProjectSubscription.Status.PAST_DUE],
        project__is_active=True, project__account__is_active=True,
        current_period_end__lte=cutoff, metadata__has_key="renewal_token",
    ).filter(~Exists(unresolved)).order_by("current_period_end", "pk")
    # The limit bounds charge attempts, not candidates examined. Scan with a
    # stable keyset so temporarily blocked rows cannot pin the first page.
    # reserve_renewal still rechecks every condition under the workspace lock.
    batch_size = 100
    count = 0
    after = None
    while count < batch_size:
        page = due
        if after is not None:
            end, pk = after
            page = page.filter(
                Q(current_period_end__gt=end) | Q(current_period_end=end, pk__gt=pk)
            )
        rows = list(page.values_list("current_period_end", "pk")[:batch_size])
        if not rows:
            break
        for end, sub_id in rows:
            after = (end, sub_id)
            try:
                payload = reserve_renewal(sub_id)
            except ProjectSubscription.DoesNotExist:
                # A deleted subscription cannot be charged.
                continue
            if not payload:
                continue
            try:
                _paystack("/transaction/charge_authorization", payload=payload)
                _reconcile_verified_payment(payload["reference"])
            except ValueError:
                # The request may have reached Paystack. Only verify it again;
                # never send another charge request for the same renewal.
                pass
            count += 1
            if count == batch_size:
                break
    return count
