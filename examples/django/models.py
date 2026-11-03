"""Add this model to the Django app that receives webhook deliveries.

Run python manage.py makemigrations && python manage.py migrate after copying it.
"""

from django.db import models


class ReceivedWebhook(models.Model):
    # One receipt per gateway delivery event, across retries.
    event_id = models.UUIDField(primary_key=True)
    event_type = models.CharField(max_length=160)
    received_at = models.DateTimeField(auto_now_add=True)
