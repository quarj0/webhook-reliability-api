"""Process confirmed erasures and reapply them offline after a restore."""

import json
from datetime import timedelta
from secrets import compare_digest

import psycopg
from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError
from django.db import DatabaseError, transaction
from django.db.models import Q
from django.utils import timezone

from apps.billing.go_escrow import GoEscrowConflict, seal_and_reconcile
from apps.billing.models import WorkspaceGoAllocation
from apps.controlplane.account_erasure import (
    expired_challenges,
    purge_django,
    unsettled_billing,
)
from apps.controlplane.account_erasure_stores import (
    go_project_erasure,
    identity_digest,
    initialize_journal,
    journal_entries,
)
from apps.controlplane.models import AccountErasure, AccountMembership, RetainedFinancialRecord
from apps.webhooks.models import Account, Project

User = get_user_model()
DRAIN_WINDOW = timedelta(seconds=60)


def validate_frozen_scope(job, user, *, allow_bound_go=False):
    if user.is_active or Account.objects.filter(id__in=job.workspace_ids, is_active=True).exists():
        raise CommandError("The erasure scope must be frozen before purge.")
    if (
        AccountMembership.objects.filter(account_id__in=job.workspace_ids)
        .exclude(user=user)
        .exists()
    ):
        raise CommandError("A frozen workspace has another member. Review the erasure scope.")
    projects = {
        str(project)
        for project in Project.objects.filter(account_id__in=job.workspace_ids).values_list(
            "id", flat=True
        )
    }
    if projects != set(job.project_ids) or unsettled_billing(
        job.workspace_ids, allow_bound_go=allow_bound_go,
    ):
        raise CommandError("Workspace scope or billing changed. Review the erasure before purge.")


def settle_frozen_go_allocations(job_id):
    # Settlement commits its own durable Django transactions. Do not wrap it
    # in the purge transaction or hold the Django workspace lock across Go I/O.
    with transaction.atomic():
        job = AccountErasure.objects.filter(pk=job_id, confirmed_at__isnull=False).first()
        if job is None:
            return
        user = User.objects.get(pk=job.user_id)
        validate_frozen_scope(job, user, allow_bound_go=True)
        allocations = list(
            WorkspaceGoAllocation.objects.filter(
                workspace_id__in=job.workspace_ids, consumed__isnull=True,
            ).order_by("workspace_id", "epoch").values_list("workspace_id", "pk")
        )
    if not allocations:
        return
    # The scope is already frozen, so no new grant can be reserved. Disable
    # execution before sealing intake and reconciling final usage.
    go_project_erasure(job.project_ids, workspaces=job.workspace_ids, purge=False)
    with psycopg.connect(
        settings.ACCOUNT_ERASURE_GO_DATABASE_URL, connect_timeout=5, autocommit=True,
    ) as target:
        for workspace_id, allocation_id in allocations:
            try:
                seal_and_reconcile(target, workspace_id=workspace_id, allocation_id=allocation_id)
            except WorkspaceGoAllocation.DoesNotExist:
                if AccountErasure.objects.filter(pk=job_id).exists():
                    raise CommandError("The frozen Go allocation disappeared.") from None
                return


@transaction.atomic
def process(job_id):
    job = (
        AccountErasure.objects.select_for_update(skip_locked=True)
        .filter(pk=job_id, confirmed_at__isnull=False)
        .first()
    )
    if job is None:
        return
    user = User.objects.select_for_update().get(pk=job.user_id)
    validate_frozen_scope(job, user)
    # Also normalize already-confirmed jobs created before project freezing.
    Project.objects.filter(account_id__in=job.workspace_ids, is_active=True).update(
        is_active=False, updated_at=timezone.now(),
    )
    if job.purge_after is None:
        go_project_erasure(job.project_ids, workspaces=job.workspace_ids, purge=False)
        job.purge_after = timezone.now() + DRAIN_WINDOW
        job.save(update_fields=["purge_after"])
    elif job.purge_after <= timezone.now():
        go_project_erasure(job.project_ids, workspaces=job.workspace_ids, purge=True)
        purge_django(user, job.workspace_ids, job.project_ids)


@transaction.atomic
def reapply(user_id, digest, accounts, projects):
    user = User.objects.select_for_update().filter(pk=user_id).first()
    if user is None:
        if Account.objects.filter(id__in=accounts).exists():
            raise CommandError("Restored workspaces require manual erasure reconciliation.")
        go_project_erasure(list(projects), workspaces=list(accounts), purge=True)
        return
    if not compare_digest(identity_digest(user.email), digest):
        raise CommandError("The restored account identity conflicts with the erasure journal.")
    # Restoring an older snapshot may expose additional workspace memberships.
    # Refuse to serve the restored store until this scope is reconciled.
    if AccountMembership.objects.filter(account_id__in=accounts).exclude(user=user).exists():
        raise CommandError("Restored ownership conflicts with the deletion ledger.")
    project_ids = set(projects) | set(
        Project.objects.filter(account_id__in=accounts).values_list("id", flat=True)
    )
    if unsettled_billing(accounts):
        raise CommandError("Restored billing or Go escrow requires reconciliation before erasure.")
    go_project_erasure(list(project_ids), workspaces=list(accounts), purge=True)
    purge_django(user, accounts, project_ids)


class Command(BaseCommand):
    help = "Initialize, process or reapply account erasures."

    def add_arguments(self, parser):
        group = parser.add_mutually_exclusive_group()
        group.add_argument("--init-journal", action="store_true")
        group.add_argument("--restore-offline", action="store_true")
        group.add_argument(
            "--status", action="store_true", help="Read-only aggregate erasure status.",
        )

    def handle(self, *args, **options):
        if options["status"]:
            now = timezone.now()
            confirmed = AccountErasure.objects.filter(confirmed_at__isnull=False)
            due = confirmed.filter(Q(purge_after__isnull=True) | Q(purge_after__lte=now))
            self.stdout.write(json.dumps({
                "enabled": settings.ACCOUNT_ERASURE_ENABLED,
                "confirmed_pending": confirmed.count(),
                "due": due.count(),
                "draining": confirmed.filter(purge_after__gt=now).count(),
                "workspaces_total": Account.objects.count(),
                "workspaces_active": Account.objects.filter(is_active=True).count(),
                "workspaces_without_members": Account.objects.filter(
                    memberships__isnull=True,
                ).count(),
                "projects_total": Project.objects.count(),
                "projects_active": Project.objects.filter(
                    is_active=True, account__is_active=True,
                ).count(),
                "projects_active_under_inactive_workspace": Project.objects.filter(
                    is_active=True, account__is_active=False,
                ).count(),
            }, sort_keys=True))
            return
        if not settings.ACCOUNT_ERASURE_ENABLED:
            raise CommandError("Configure and enable account erasure before running this command.")
        try:
            if options["init_journal"]:
                initialize_journal()
                return
            if options["restore_offline"]:
                for entry in journal_entries():
                    reapply(*entry)
                return
            now = timezone.now()
            expired_challenges().delete()
            RetainedFinancialRecord.objects.filter(expires_at__lte=now).delete()
            ids = list(
                AccountErasure.objects.filter(confirmed_at__isnull=False)
                .filter(Q(purge_after__isnull=True) | Q(purge_after__lte=now))
                .order_by("confirmed_at")
                .values_list("pk", flat=True)[:100]
            )
            failed = False
            for job_id in ids:
                try:
                    settle_frozen_go_allocations(job_id)
                    process(job_id)
                except (psycopg.Error, DatabaseError, CommandError, GoEscrowConflict) as exc:
                    self.stderr.write(
                        f"Account erasure {job_id} is pending review ({type(exc).__name__})."
                    )
                    failed = True
            if failed:
                raise CommandError("One or more account erasures need attention.")
        except psycopg.Error, DatabaseError:
            raise CommandError("Account erasure could not reach a required store.") from None
