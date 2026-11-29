import uuid

from django.db import models


class WorkspaceGoAllocation(models.Model):
    """Immutable source-side reservation for one Go metering month."""

    class Source(models.TextChoices):
        TEAM = "team", "Team prepaid period"
        FLEX = "flex", "Flex credits"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    workspace = models.ForeignKey("webhooks.Account", on_delete=models.CASCADE)
    subscription = models.ForeignKey("controlplane.ProjectSubscription", on_delete=models.CASCADE)
    epoch = models.PositiveBigIntegerField()
    target_id = models.UUIDField(null=True)
    month = models.DateField()
    source = models.CharField(max_length=4, choices=Source)
    period_start = models.DateTimeField(null=True)
    expires_at = models.DateTimeField()
    units = models.PositiveBigIntegerField()
    project_ids = models.JSONField()
    refund_seal_requested_at = models.DateTimeField(null=True)
    consumed = models.PositiveBigIntegerField(null=True)
    observed_consumed = models.PositiveBigIntegerField(null=True)
    usage_observed_at = models.DateTimeField(null=True)
    project_usage = models.JSONField(null=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["workspace", "month"], name="go_escrow_month"),
            models.UniqueConstraint(fields=["workspace", "epoch"], name="go_escrow_epoch"),
            models.CheckConstraint(
                condition=models.Q(units__gt=0, epoch__gt=0),
                name="go_escrow_positive",
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(consumed__isnull=True) | models.Q(consumed__lte=models.F("units"))
                ),
                name="go_escrow_consumed",
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(observed_consumed__isnull=True)
                    | models.Q(observed_consumed__lte=models.F("units"), consumed__isnull=True,
                               usage_observed_at__isnull=False)
                ),
                name="go_escrow_observed_consumed",
            ),
        ]
