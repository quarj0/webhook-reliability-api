"""Retired project-specific commercial grant; canonical Enterprise is required."""

from django.core.management.base import BaseCommand, CommandError


class Command(BaseCommand):
    help = "Retired; mTLS preparation is included in the canonical Enterprise contract."

    def add_arguments(self, parser):
        parser.add_argument("--workspace")
        parser.add_argument("--project")
        parser.add_argument("--environment")
        parser.add_argument("--days")
        parser.add_argument("--revoke", action="store_true")
        parser.add_argument("--confirm-project")

    def handle(self, *args, **options):
        raise CommandError(
            "Project feature grants are retired; use the approved canonical Enterprise contract."
        )
