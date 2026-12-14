"""Issue starter credentials only when the interactive caller can display them once."""""
from datetime import timedelta

from django.conf import settings
from django.utils import timezone

from apps.webhooks.models import APIKey


def wants_initial_key(request):
    return (
        getattr(request.auth, "name", None) == "Dashboard session"
        and request.headers.get("X-Hookstride-Initial-Key") == "1"
    )


def issue_initial_key(project):
    days = settings.CONTROL_API_KEY_DEFAULT_EXPIRY_DAYS
    _, raw = APIKey.issue(
        project=project, name="Default API key",
        expires_at=timezone.now() + timedelta(days=days) if days > 0 else None,
    )
    return raw
