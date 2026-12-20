"""Verify an explicitly provided local sandbox fixture without enabling routing."""

import os
import sys

from django.core.management.base import BaseCommand, CommandError

from apps.ingress.braintree_sandbox_sdk import (
    MAX_FORM_BYTES,
    BraintreeSandboxRejected,
    SandboxCredentials,
    verify_sandbox_notification,
)


class Command(BaseCommand):
    help = "Verify one sandbox callback from standard input. No network or database writes."

    def handle(self, *args, **options):
        if os.getenv("HOOKSTRIDE_BRAINTREE_SANDBOX_VERIFY") != "1":
            raise CommandError("Braintree sandbox verification is not enabled.")
        try:
            result = verify_sandbox_notification(
                sys.stdin.buffer.read(MAX_FORM_BYTES + 1),
                SandboxCredentials(
                    os.environ["BRAINTREE_SANDBOX_MERCHANT_ID"],
                    os.environ["BRAINTREE_SANDBOX_PUBLIC_KEY"],
                    os.environ["BRAINTREE_SANDBOX_PRIVATE_KEY"],
                ),
            )
        except ImportError:
            raise CommandError("Install the braintree-sandbox dependency group first.") from None
        except KeyError:
            raise CommandError("Configure the three sandbox credential variables.") from None
        except BraintreeSandboxRejected:
            raise CommandError("The Braintree sandbox callback was rejected.") from None
        self.stdout.write(f"Verified sandbox callback: {result.event_type}")
