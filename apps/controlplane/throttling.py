from django.conf import settings
from rest_framework.throttling import AnonRateThrottle


class ControlAuthRateThrottle(AnonRateThrottle):
    scope = "control_auth"

    def get_rate(self):
        return settings.CONTROL_AUTH_RATE
