"""Expire exactly one disposable Team test subscription; the normal worker renews it."""

from uuid import UUID

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from apps.billing.renewal import renewal_available, unseal
from apps.billing.workspace_entitlements import lock_workspace
from apps.controlplane.models import BillingRecord, ProjectSubscription


class Command(BaseCommand):
    help = "Make one disposable Paystack test-mode Team subscription due now."

    def add_arguments(self, parser):
        parser.add_argument("--project", required=True, type=UUID)
        parser.add_argument("--confirm", action="store_true")

    def handle(self, *args, **options):
        if not (
            settings.HOOKSTRIDE_RENEWAL_SANDBOX
            and settings.PAYSTACK_SECRET_KEY.startswith(("sk_test_", "rk_test_"))
            and renewal_available()
        ):
            raise CommandError("Requires the explicit sandbox flag, test keys and renewal key.")

        project_id = options["project"]
        initial = ProjectSubscription.objects.filter(project_id=project_id).select_related(
            "project"
        ).first()
        if initial is None:
            raise CommandError("Project subscription not found.")
        with transaction.atomic():
            lock_workspace(initial.project.account_id)
            sub = ProjectSubscription.objects.select_for_update().select_related(
                "project"
            ).get(pk=initial.pk)
            if not (
                sub.plan_code == "team" and sub.provider == ProjectSubscription.Provider.DIRECT
                and sub.status == ProjectSubscription.Status.ACTIVE
                and sub.project.is_active and sub.project.account.is_active
                and sub.current_period_end and sub.current_period_end > timezone.now()
                and isinstance(unseal((sub.metadata or {}).get("renewal_token", "")), dict)
            ):
                raise CommandError("Select an active Team test project with verified auto-renewal.")
            if sub.billing_records.filter(status=BillingRecord.Status.PENDING).exists():
                raise CommandError("Resolve pending payment attempts first.")
            if not options["confirm"]:
                self.stdout.write(
                    "Dry run: would end this test pass now. Re-run with --confirm "
                    "only on disposable staging data."
                )
                return
            sub.current_period_end = timezone.now()
            sub.save(update_fields=["current_period_end", "updated_at"])
        self.stdout.write(self.style.SUCCESS(
            "Test period is due. The scheduled renewal worker will use the test authorization."
        ))
