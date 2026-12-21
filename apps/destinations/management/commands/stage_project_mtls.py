"""Provision a custom-contract mTLS preparation entitlement (no runtime activation)."""

from datetime import timedelta
from uuid import UUID

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from apps.billing.workspace_entitlements import lock_workspace
from apps.controlplane.models import WorkspaceAuditEvent
from apps.destinations.models import ProjectMTLSEntitlement
from apps.webhooks.models import Account, Project


class Command(BaseCommand):
    help = "Prepare or revoke a project-scoped custom-contract mTLS entitlement."

    def add_arguments(self, parser):
        parser.add_argument("--workspace", type=UUID, required=True)
        parser.add_argument("--project", type=UUID, required=True)
        parser.add_argument(
            "--environment", choices=[Project.Environment.PRODUCTION], required=True
        )
        parser.add_argument("--days", type=int)
        parser.add_argument("--revoke", action="store_true")
        parser.add_argument("--confirm-project", type=UUID, required=True)

    @transaction.atomic
    def handle(self, *args, **opts):
        if opts["confirm_project"] != opts["project"]:
            raise CommandError("Confirmation must match the exact project.")
        if opts["revoke"] == (opts["days"] is not None):
            raise CommandError("Specify either --revoke or --days (1–366).")
        if opts["days"] is not None and not 1 <= opts["days"] <= 366:
            raise CommandError("Specify a validity period of 1–366 days.")
        account = Account.objects.filter(pk=opts["workspace"], is_active=True).first()
        if account is None:
            raise CommandError("The workspace is unavailable.")
        lock_workspace(account.pk, require_active=True)
        project = (
            Project.objects.select_for_update()
            .filter(
                id=opts["project"],
                account_id=account.pk,
                environment=opts["environment"],
                is_active=True,
            )
            .first()
        )
        if project is None:
            raise CommandError("No active project matches the exact workspace and environment.")
        grant = ProjectMTLSEntitlement.objects.select_for_update().filter(project=project).first()
        if grant is not None and (
            grant.account_id != project.account_id or grant.environment != project.environment
        ):
            raise CommandError("An existing entitlement has a different scope.")
        now = timezone.now()
        if opts["revoke"]:
            if grant is None or grant.revoked_at is not None:
                self.stdout.write("No active mTLS preparation entitlement to revoke.")
                return
            grant.revoked_at = now
            grant.save(update_fields=["revoked_at"])
            action = "mtls.entitlement.revoked"
        else:
            grant, _ = ProjectMTLSEntitlement.objects.update_or_create(
                project=project,
                defaults={
                    "account": account,
                    "environment": project.environment,
                    "expires_at": now + timedelta(days=opts["days"]),
                    "revoked_at": None,
                },
            )
            action = "mtls.entitlement.prepared"
        WorkspaceAuditEvent.objects.create(
            account=account,
            action=action,
            subject=str(project.pk),
            metadata={"environment": project.environment},
        )
        self.stdout.write("Preparation entitlement updated. Delivery authentication unchanged.")
