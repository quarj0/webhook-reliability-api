import hashlib

from django.conf import settings
from django.db import IntegrityError, transaction
from django.utils import timezone
from rest_framework.exceptions import AuthenticationFailed

from apps.webhooks.models import Account, Project

from .models import ExternalConsumerIdentity, ProjectSubscription, SubscriptionEvent


def _plan_quota(plan_code: str) -> int | None:
    quotas = settings.RAPIDAPI_PLAN_EVENT_QUOTAS
    if plan_code not in quotas:
        raise AuthenticationFailed("Unsupported RapidAPI subscription plan.")
    return quotas[plan_code]


def _sync_existing_identity(
    identity: ExternalConsumerIdentity,
    *,
    plan_code: str,
    quota: int | None,
    metadata: dict,
) -> ExternalConsumerIdentity:
    project = identity.project
    now = timezone.now()
    (
        subscription,
        created,
    ) = ProjectSubscription.objects.select_for_update().get_or_create(
        project=project,
        defaults={
            "provider": ProjectSubscription.Provider.RAPIDAPI,
            "plan_code": plan_code,
            "status": ProjectSubscription.Status.ACTIVE,
            "external_customer_id": identity.external_id,
            "metadata": metadata,
        },
    )

    previous_plan = subscription.plan_code
    subscription.provider = ProjectSubscription.Provider.RAPIDAPI
    subscription.plan_code = plan_code
    subscription.status = ProjectSubscription.Status.ACTIVE
    subscription.external_customer_id = identity.external_id
    subscription.metadata = metadata
    subscription.save(
        update_fields=[
            "provider",
            "plan_code",
            "status",
            "external_customer_id",
            "metadata",
            "updated_at",
        ]
    )

    if created:
        SubscriptionEvent.objects.create(
            subscription=subscription,
            event_type="subscription.created",
            payload={"plan_code": plan_code, "source": "rapidapi"},
        )
    elif previous_plan != plan_code:
        SubscriptionEvent.objects.create(
            subscription=subscription,
            event_type="subscription.plan_changed",
            payload={
                "previous_plan_code": previous_plan,
                "plan_code": plan_code,
                "source": "rapidapi",
            },
        )

    if project.monthly_event_quota != quota:
        project.monthly_event_quota = quota
        project.save(update_fields=["monthly_event_quota", "updated_at"])

    identity.metadata = metadata
    identity.last_seen_at = now
    identity.save(update_fields=["metadata", "last_seen_at"])
    return identity


def provision_rapidapi_identity(
    *,
    external_user: str,
    subscription_name: str,
    metadata: dict | None = None,
) -> ExternalConsumerIdentity:
    external_user = external_user.strip()
    if not external_user:
        raise AuthenticationFailed("RapidAPI user identity is missing.")

    plan_code = subscription_name.strip().upper()
    if not plan_code:
        raise AuthenticationFailed("RapidAPI subscription is missing.")

    quota = _plan_quota(plan_code)
    request_metadata = {**(metadata or {}), "subscription": plan_code}
    provider = ExternalConsumerIdentity.Provider.RAPIDAPI

    try:
        with transaction.atomic():
            identity = (
                ExternalConsumerIdentity.objects.select_for_update()
                .select_related("project__account")
                .filter(provider=provider, external_id=external_user)
                .first()
            )
            if identity is not None:
                return _sync_existing_identity(
                    identity,
                    plan_code=plan_code,
                    quota=quota,
                    metadata=request_metadata,
                )

            digest = hashlib.sha256(external_user.encode()).hexdigest()[:16]
            account = Account.objects.create(
                name=f"RapidAPI / {external_user}"[:120],
                slug=f"rapidapi-{digest}",
            )
            project = Project.objects.create(
                account=account,
                name="RapidAPI",
                slug="default",
                monthly_event_quota=quota,
            )
            subscription = ProjectSubscription.objects.create(
                project=project,
                provider=ProjectSubscription.Provider.RAPIDAPI,
                plan_code=plan_code,
                status=ProjectSubscription.Status.ACTIVE,
                external_customer_id=external_user,
                metadata=request_metadata,
            )
            identity = ExternalConsumerIdentity.objects.create(
                provider=provider,
                external_id=external_user,
                project=project,
                metadata=request_metadata,
            )
            SubscriptionEvent.objects.create(
                subscription=subscription,
                event_type="subscription.created",
                payload={"plan_code": plan_code, "source": "rapidapi"},
            )
            return identity
    except IntegrityError:
        # A simultaneous first request for the same external user can race on
        # the unique identity constraint. The losing transaction rolls back its
        # account/project creation, then synchronizes against the winner.
        with transaction.atomic():
            identity = (
                ExternalConsumerIdentity.objects.select_for_update()
                .select_related("project__account")
                .get(provider=provider, external_id=external_user)
            )
            return _sync_existing_identity(
                identity,
                plan_code=plan_code,
                quota=quota,
                metadata=request_metadata,
            )
