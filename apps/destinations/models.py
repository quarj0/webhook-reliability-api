"""Short-lived readback of separately commissioned Go replay capability."""

from django.db import models


class ProjectReplayRuntime(models.Model):
    project = models.OneToOneField(
        "webhooks.Project", primary_key=True, on_delete=models.CASCADE,
    )
    handoff_epoch = models.UUIDField()
    plan = models.CharField(max_length=4)
    verified_until = models.DateTimeField()
    # Only saved preference identities, never sealed receiver configuration.
    policies = models.JSONField(default=dict)
