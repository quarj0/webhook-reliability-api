"""Paid customer-hostname authorities and durable external provisioning intent."""

import uuid

from django.db import models


class PortalDomainHostingEntitlement(models.Model):
    """Explicitly approved Flex hosting service period, never a checkout or grant API."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    workspace = models.ForeignKey("webhooks.Account", on_delete=models.CASCADE)
    reference = models.CharField(max_length=160, unique=True)
    valid_from = models.DateTimeField()
    valid_until = models.DateTimeField()
    approved_at = models.DateTimeField()
    revoked_at = models.DateTimeField(null=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=models.Q(valid_until__gt=models.F("valid_from"))
                & ~models.Q(reference=""),
                name="portal_domain_addon_window",
            ),
        ]


class PortalDomainBudget(models.Model):
    """Singleton row for global provider capacity admission, not a feature entitlement."""

    id = models.PositiveSmallIntegerField(primary_key=True, default=1, editable=False)

    class Meta:
        constraints = [
            models.CheckConstraint(condition=models.Q(id=1), name="portal_domain_budget_one"),
        ]


class PortalDomain(models.Model):
    class State(models.TextChoices):
        PROOF_REQUIRED = "proof_required", "DNS proof required"
        PROVISIONING = "provisioning", "Certificate provisioning"
        ACTIVE = "active", "Active"
        DELETING = "deleting", "Removal pending"
        RETIRED = "retired", "Retired"

    class Authority(models.TextChoices):
        TEAM = "team", "Team"
        CUSTOM = "custom", "Custom"
        FLEX = "flex_addon", "Flex hosting add-on"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    # Account deletion must not orphan a billable provider hostname. Keep the
    # removal intent without retaining a deleted workspace's identifiers.
    workspace = models.OneToOneField(
        "webhooks.Account",
        null=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )
    hostname = models.CharField(max_length=253, db_index=True)
    generation = models.UUIDField(default=uuid.uuid4, editable=False)
    state = models.CharField(max_length=20, choices=State.choices)
    authority_kind = models.CharField(max_length=12, choices=Authority.choices, blank=True)
    authority_id = models.UUIDField(null=True)
    authority_epoch = models.UUIDField(null=True)
    addon_id = models.UUIDField(null=True)
    addon_until = models.DateTimeField(null=True)
    cname_target = models.CharField(max_length=253)
    dns_challenge = models.CharField(max_length=64, blank=True)
    pending_until = models.DateTimeField(null=True)
    ready_until = models.DateTimeField(null=True)
    # This is written and committed before sending any provider POST. Do not
    # retry uncertain creates or release their capacity reservation blindly.
    create_intent_at = models.DateTimeField(null=True)
    provider_zone = models.CharField(max_length=32, blank=True)
    provider_id = models.CharField(max_length=36, blank=True)
    next_check_at = models.DateTimeField()
    last_result = models.CharField(max_length=32, blank=True)

    class Meta:
        indexes = [models.Index(fields=["state", "next_check_at"], name="portal_domain_due_idx")]
        constraints = [
            models.UniqueConstraint(
                fields=["hostname"],
                condition=models.Q(create_intent_at__isnull=False),
                name="portal_domain_reserved_hostname",
            ),
            models.CheckConstraint(
                condition=models.Q(
                    state__in=[
                        "proof_required",
                        "provisioning",
                        "active",
                        "deleting",
                        "retired",
                    ]
                ),
                name="portal_domain_state_valid",
            ),
            models.CheckConstraint(
                condition=models.Q(create_intent_at__isnull=True, provider_id="", provider_zone="")
                | (models.Q(create_intent_at__isnull=False) & ~models.Q(provider_zone="")),
                name="portal_domain_intent_bound",
            ),
            models.CheckConstraint(
                condition=~models.Q(state="retired")
                | models.Q(
                    workspace__isnull=True,
                    authority_id__isnull=True,
                    authority_epoch__isnull=True,
                    addon_id__isnull=True,
                    addon_until__isnull=True,
                    create_intent_at__isnull=True,
                    provider_zone="",
                    provider_id="",
                    dns_challenge="",
                    ready_until__isnull=True,
                ),
                name="portal_domain_retired_scrub",
            ),
        ]


class PortalDomainSession(models.Model):
    # A removed/reclaimed hostname may never turn a previous domain token into
    # an ordinary origin-only token. The generation is compared on every use.
    session = models.OneToOneField("customer_portal.PortalSession", on_delete=models.CASCADE)
    domain = models.ForeignKey(PortalDomain, on_delete=models.PROTECT)
    generation = models.UUIDField()
