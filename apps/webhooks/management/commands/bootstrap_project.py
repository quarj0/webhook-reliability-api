from django.core.management.base import BaseCommand, CommandError
from rest_framework.exceptions import PermissionDenied

from apps.webhooks.models import Account, APIKey, Project


class Command(BaseCommand):
    help = "Create or reuse an account/project and issue a new API key."

    def add_arguments(self, parser):
        parser.add_argument("--account-name", default="Legacy Account")
        parser.add_argument("--account-slug", default="legacy")
        parser.add_argument("--project-name", default="Default")
        parser.add_argument("--project-slug", default="default")
        parser.add_argument("--key-name", default="Local development")

    def handle(self, *args, **options):
        account, account_created = Account.objects.get_or_create(
            slug=options["account_slug"],
            defaults={"name": options["account_name"]},
        )
        project, project_created = Project.objects.get_or_create(
            account=account,
            slug=options["project_slug"],
            defaults={"name": options["project_name"]},
        )
        try:
            api_key, raw_key = APIKey.issue(project=project, name=options["key_name"])
        except PermissionDenied as exc:
            raise CommandError(str(exc.detail["detail"])) from exc

        account_status = "created" if account_created else "reused"
        project_status = "created" if project_created else "reused"
        self.stdout.write(
            self.style.SUCCESS(
                f"Account {account.slug} {account_status}; "
                f"project {project.slug} {project_status}."
            )
        )
        self.stdout.write(f"API key id: {api_key.id}")
        self.stdout.write(
            self.style.WARNING("Copy this key now; it is not stored in plaintext:")
        )
        self.stdout.write(raw_key)
