"""Django application configuration for the security domain."""

from django.apps import AppConfig


class SecurityConfig(AppConfig):
    name = "apps.security"
    verbose_name = "Security"

    def ready(self):
        from django.contrib.auth.signals import user_logged_in

        from apps.security.recovery_generation import bind_browser_session

        user_logged_in.connect(bind_browser_session, dispatch_uid="hookstride_recovery_generation")
