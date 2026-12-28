"""Render exact reviewed billing QA installation contract; no runtime action."""

import json

from django.core.management.base import BaseCommand, CommandError

from apps.billing.runtime_install_manifest import review_install_contract


class Command(BaseCommand):
    help = "Render the review-only billing installation manifest. No database or provider changes."
    requires_system_checks = []

    def add_arguments(self, parser):
        parser.add_argument("--expected-manifest")

    def handle(self, *args, **options):
        try:
            contract = review_install_contract()
        except (OSError, RuntimeError):
            raise CommandError("Exact reviewed runtime source unavailable.") from None
        expected = options["expected_manifest"]
        if expected is not None and expected != contract["runtime_manifest_digest"]:
            raise CommandError("Reviewed runtime manifest differs.")
        self.stdout.write(json.dumps(contract, sort_keys=True, separators=(",", ":")))
