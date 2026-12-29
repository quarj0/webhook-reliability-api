"""Run a single ordered DEV fleet refresh with one Django startup."""
from uuid import UUID

from django.core.management import call_command
from django.core.management.base import BaseCommand


class Command(BaseCommand):
    help = "Check the pinned fleet, prepare inactive projects, then commission once."

    def add_arguments(self, parser):
        parser.add_argument("--expected-target-id", type=UUID, required=True)
        parser.add_argument("--apply", action="store_true", required=True)

    def handle(self, *args, **options):
        # The outer command already ran Django system checks. Each child still
        # parses its own arguments, opens its own target and verifies authority.
        # Never catch a phase failure or wrap the durable phases in a transaction.
        target = str(options["expected_target_id"])
        for command, mode in (
            ("commission_go_fleet", "--check"),
            ("prepare_go_fleet", "--apply"),
            ("commission_go_fleet", "--apply"),
        ):
            call_command(command, mode, "--expected-target-id", target,
                         stdout=self.stdout, stderr=self.stderr)
