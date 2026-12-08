import os

from celery import Celery

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")

app = Celery("webhook_reliability")
app.config_from_object("django.conf:settings", namespace="CELERY")
app.autodiscover_tasks()
# Register the private task without adding any recurring schedule.
app.autodiscover_tasks(["apps.alerts"], related_name="django_recovery_scheduler")
