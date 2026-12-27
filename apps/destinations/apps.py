"""Project-scoped outbound destination administration."""

from django.apps import AppConfig


class DestinationsConfig(AppConfig):
    name = "apps.destinations"

    def ready(self):
        from django.db.models.signals import post_migrate

        from .studio_trust import publish_studio_verifier

        post_migrate.connect(publish_studio_verifier, sender=self, dispatch_uid="studio-verifier")
