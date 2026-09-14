from django.apps import AppConfig


class ControlPlaneConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.controlplane"
    verbose_name = "Commercial Control Plane"

    def ready(self):
        from . import schema  # noqa: F401
