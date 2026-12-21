"""Operator-only, expiring entitlement for the inactive SAML draft API."""

import uuid

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from apps.controlplane.models import WorkspaceAuditEvent
from apps.security.models import WorkspaceSAMLConfiguration, WorkspaceSAMLDomain
from apps.webhooks.models import Account


class Command(BaseCommand):
    help = "Stage or revoke SAML configuration access after a custom contract is approved."

    def add_arguments(self, parser):
        parser.add_argument("workspace_id", type=uuid.UUID)
        operation = parser.add_mutually_exclusive_group(required=True)
        operation.add_argument("--contract-expires-at")
        operation.add_argument("--revoke", action="store_true")

    @transaction.atomic
    def handle(self, *args, **options):
        expires = None
        if not options["revoke"]:
            try:
                expires = parse_datetime(options["contract_expires_at"])
            except ValueError as exc:
                raise CommandError("Use a future ISO-8601 timestamp with timezone.") from exc
            if expires is None or timezone.is_naive(expires) or expires <= timezone.now():
                raise CommandError("Use a future ISO-8601 timestamp with timezone.")
        try:
            account = Account.objects.select_for_update().get(
                pk=options["workspace_id"],
                is_active=True,
            )
        except Account.DoesNotExist as exc:
            raise CommandError("Active workspace not found.") from exc
        config, _ = WorkspaceSAMLConfiguration.objects.select_for_update().get_or_create(
            account=account,
        )
        old_expiry = config.contract_expires_at
        config.contract_expires_at = expires
        if expires is None or old_expiry is None or old_expiry <= timezone.now():
            config.revision = uuid.uuid4()
            config.bindings.all().delete()
            WorkspaceSAMLDomain.objects.filter(configuration=config).delete()
        config.save(update_fields=["contract_expires_at", "revision", "updated_at"])
        WorkspaceAuditEvent.objects.create(
            account=account,
            action="saml.entitlement.revoked" if options["revoke"] else "saml.entitlement.granted",
            metadata={"expires_at": expires.isoformat() if expires else None},
        )
        self.stdout.write(
            "SAML configuration entitlement updated."
        )
