"""Explicit owner verification of a previously paid disposable Paystack test receipt."""

from django.core.management.base import BaseCommand, CommandError

from apps.billing.payment_sandbox_evidence import verify_existing_sandbox_payment


class Command(BaseCommand):
    help="Verify an existing Paystack test transaction; never charge or enable checkout."

    def add_arguments(self,parser):
        parser.add_argument("--reference",required=True)
        parser.add_argument("--expected-amount-minor",required=True,type=int)
        parser.add_argument("--runtime-manifest",required=True)

    def handle(self,*args,**options):
        try:
            evidence=verify_existing_sandbox_payment(
                options["reference"],options["expected_amount_minor"],options["runtime_manifest"],
            )
        except ValueError:
            raise CommandError(
                "Exact test-mode verification unavailable; no evidence recorded.",
            ) from None
        self.stdout.write(
            self.style.SUCCESS(f"Verified nonpayable sandbox evidence: {evidence.pk}.")
        )
