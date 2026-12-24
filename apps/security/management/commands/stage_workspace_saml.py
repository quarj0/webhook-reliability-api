"""Retired feature-specific rollout command."""
import uuid

from django.core.management.base import BaseCommand, CommandError


class Command(BaseCommand):
    help = "Retired: SAML uses canonical Enterprise commercial entitlement."

    def add_arguments(self, parser):
        parser.add_argument("workspace_id", type=uuid.UUID)
        action = parser.add_mutually_exclusive_group(required=True)
        action.add_argument("--contract-expires-at")
        action.add_argument("--revoke", action="store_true")

    def handle(self, *args, **options):
        raise CommandError(
            "Feature-specific SAML staging is retired. "
            "Record or revoke a real approved Enterprise agreement with record_enterprise_contract."
        )
