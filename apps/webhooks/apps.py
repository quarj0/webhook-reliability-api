from django.apps import AppConfig


class WebhooksConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.webhooks"
    verbose_name = "Webhook Delivery"

    def ready(self):
        from . import checks, schema  # noqa: F401
