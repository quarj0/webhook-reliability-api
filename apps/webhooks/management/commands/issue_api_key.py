from datetime import timedelta

from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone
from rest_framework.exceptions import PermissionDenied

from apps.webhooks.models import APIKey, Project


class Command(BaseCommand):
    help = "Issue a new API key for an existing project."

    def add_arguments(self, parser):
        parser.add_argument("--account-slug", default="legacy")
        parser.add_argument("--project-slug", default="default")
        parser.add_argument("--name", default="API key")
        parser.add_argument("--expires-days", type=int)

    def handle(self, *args, **options):
        try:
            project = Project.objects.select_related("account").get(
                account__slug=options["account_slug"],
                slug=options["project_slug"],
            )
        except Project.DoesNotExist as exc:
            raise CommandError(
                "Project not found for the supplied account/project slugs."
            ) from exc

        expires_days = options["expires_days"]
        if expires_days is not None and expires_days < 1:
            raise CommandError("--expires-days must be at least 1.")

        try:
            api_key, raw_key = APIKey.issue(
                project=project, name=options["name"],
                expires_at=timezone.now() + timedelta(days=expires_days) if expires_days else None,
            )
        except PermissionDenied as exc:
            raise CommandError(str(exc.detail["detail"])) from exc

        self.stdout.write(f"Project: {project.account.slug}/{project.slug}")
        self.stdout.write(f"API key id: {api_key.id}")
        if api_key.expires_at:
            self.stdout.write(f"Expires at: {api_key.expires_at.isoformat()}")
        self.stdout.write(
            self.style.WARNING("Copy this key now; it cannot be recovered:")
        )
        self.stdout.write(raw_key)
