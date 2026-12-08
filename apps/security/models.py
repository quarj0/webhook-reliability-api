"""Private provider capacity accounting, separate from plan entitlements."""

from django.db import models


class MailProviderBudget(models.Model):
    scope = models.SlugField(max_length=48, primary_key=True)


class MailProviderWindow(models.Model):
    budget = models.ForeignKey(MailProviderBudget, on_delete=models.CASCADE)
    kind = models.CharField(max_length=8)
    starts_at = models.DateTimeField()
    admitted_units = models.PositiveIntegerField(default=0)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=("budget", "kind", "starts_at"), name="security_mail_budget_window",
            ),
        ]


class MailProviderReservation(models.Model):
    budget = models.ForeignKey(MailProviderBudget, on_delete=models.CASCADE)
    operation_id = models.UUIDField()
    reserved_at = models.DateTimeField()

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=("budget", "operation_id"), name="security_mail_budget_operation",
            ),
        ]
