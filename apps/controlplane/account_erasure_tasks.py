from celery import shared_task
from django.conf import settings
from django.core.management import call_command


@shared_task(ignore_result=True)
def process_confirmed_account_erasure():
    if settings.ACCOUNT_ERASURE_ENABLED:
        call_command("process_account_erasure")
