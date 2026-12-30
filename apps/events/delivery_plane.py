"""Keep new deliveries for a Go pilot out of the legacy Django queue."""

from django.conf import settings
from rest_framework.exceptions import APIException


class DjangoDeliveryDisabled(APIException):
    status_code = 409
    default_code = "GO_DELIVERY_REQUIRED"
    default_detail = "This staging project uses Go delivery. Submit events to its Go API."

    def __init__(self):
        super().__init__({"detail": self.default_detail, "code": self.default_code})


def require_django_delivery(project_id):
    if str(project_id) in (
        settings.GO_DELIVERY_PROJECT_ID.lower(),
        settings.GO_DASHBOARD_PROJECT_ID.lower(),
    ):
        raise DjangoDeliveryDisabled()
