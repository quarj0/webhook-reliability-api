"""Operator-owned commercial policy proposals, separate from live entitlements."""
from django.db import models


class CommercialPolicy(models.Model):
    id = models.PositiveSmallIntegerField(default=1, editable=False, primary_key=True)
    revision = models.PositiveBigIntegerField(default=1)
    configuration = models.JSONField()
    updated_at = models.DateTimeField(auto_now=True)
