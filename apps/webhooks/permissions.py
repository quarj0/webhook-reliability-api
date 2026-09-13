import hmac

from django.conf import settings
from rest_framework.permissions import BasePermission


class HasServiceAPIKey(BasePermission):
    message = "A valid API key is required."

    def has_permission(self, request, view) -> bool:
        authorization = request.headers.get("Authorization", "")
        if not authorization.startswith("Bearer "):
            return False
        supplied_key = authorization.removeprefix("Bearer ").strip()
        expected_key = settings.WEBHOOK_API_KEY
        return bool(supplied_key) and hmac.compare_digest(supplied_key, expected_key)
