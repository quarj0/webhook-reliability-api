"""Read-only audit of the one-active-owned-workspace invariant."""

from django.core.management.base import BaseCommand, CommandError
from django.db.models import Count

from apps.controlplane.models import AccountMembership


class Command(BaseCommand):
    help = "Fail when a user owns more than one active workspace; never modify records."

    def handle(self, *args, **options):
        duplicates = (
            AccountMembership.objects.filter(
                role=AccountMembership.Role.OWNER,
                is_active=True,
                account__is_active=True,
            )
            .order_by()
            .values("user_id")
            .annotate(workspace_count=Count("account_id", distinct=True))
            .filter(workspace_count__gt=1)
        )
        count = duplicates.count()
        self.stdout.write(f"Users with multiple active owned workspaces: {count}")
        if count:
            raise CommandError(
                "Resolve duplicate ownership with a reviewed data-preserving "
                "migration before release."
            )
