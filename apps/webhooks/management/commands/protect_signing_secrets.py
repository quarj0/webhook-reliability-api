"""Backfill/rewrap destination secrets without changing any receiver signing key."""

import hmac
import json
import uuid

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.db.models import Q

from apps.webhooks.models import Endpoint
from apps.webhooks.signing_secrets import (
    decrypt_signing_secret,
    encrypted_key_id,
    keyring,
)
from apps.webhooks.standard_webhooks import decode_secret


def ciphertext(endpoint):
    if endpoint.signing_protocol == Endpoint.SigningProtocol.STANDARD_WEBHOOKS:
        return endpoint.standard_signing_secret_ciphertext
    return endpoint.signing_secret_ciphertext


def plaintext(endpoint):
    if endpoint.signing_protocol == Endpoint.SigningProtocol.STANDARD_WEBHOOKS:
        if endpoint.signing_secret_legacy or endpoint.signing_secret_ciphertext:
            raise ValueError("Conflicting destination credentials.")
        secret = decrypt_signing_secret(ciphertext(endpoint), endpoint.pk, endpoint.project_id)
        decode_secret(secret)
        return secret
    if endpoint.signing_protocol != Endpoint.SigningProtocol.HOOKSTRIDE_HMAC:
        raise ValueError("Unknown destination signing protocol.")
    if endpoint.standard_signing_secret_ciphertext:
        raise ValueError("Conflicting destination credentials.")
    if endpoint.signing_secret_ciphertext:
        secret = decrypt_signing_secret(
            endpoint.signing_secret_ciphertext, endpoint.pk, endpoint.project_id
        )
        if endpoint.signing_secret_legacy and not hmac.compare_digest(
            secret, endpoint.signing_secret_legacy
        ):
            raise ValueError("Conflicting destination credentials.")
        return secret
    if not endpoint.signing_secret_legacy:
        raise ValueError("Destination credential is missing.")
    return endpoint.signing_secret_legacy


class Command(BaseCommand):
    help = "Check destination encryption; explicitly backfill/rewrap without printing secrets."

    def add_arguments(self, parser):
        scope = parser.add_mutually_exclusive_group()
        scope.add_argument("--project")
        scope.add_argument("--all-projects", action="store_true")
        parser.add_argument("--execute", action="store_true")
        parser.add_argument("--database", default="default")

    def handle(self, *args, **options):
        keyring()  # Validate the active/decryption keys before any database write.
        if options["execute"] and not (options["project"] or options["all_projects"]):
            raise CommandError("Select --project or --all-projects before --execute.")
        if options["execute"] and settings.WEBHOOK_SIGNING_WRITE_MODE != "encrypted":
            raise CommandError("Upgrade every reader and enable encrypted writes before backfill.")
        alias = options["database"]
        query = Endpoint.objects.using(alias).filter(
            transport=Endpoint.Transport.HTTP,
        ).order_by("pk")
        if options["project"]:
            try:
                query = query.filter(project_id=uuid.UUID(options["project"]))
            except ValueError as exc:
                raise CommandError("Invalid project ID.") from exc
        counts = {
            "destinations": 0,
            "legacy_rows": 0,
            "encrypted_rows": 0,
            "invalid_rows": 0,
            "rewrapped": 0,
        }
        ids = []
        for endpoint in query.iterator(chunk_size=500):
            counts["destinations"] += 1
            counts["legacy_rows"] += bool(endpoint.signing_secret_legacy)
            counts["encrypted_rows"] += bool(ciphertext(endpoint))
            try:
                plaintext(endpoint)
            except ValueError:
                counts["invalid_rows"] += 1
            ids.append(endpoint.pk)
        if counts["invalid_rows"]:
            self.stdout.write(json.dumps(counts, sort_keys=True))
            raise CommandError(
                "Some signing keys cannot be read. Verify keyring/backup recovery; "
                "no changes were made."
            )
        if options["execute"]:
            for offset in range(0, len(ids), 500):
                with transaction.atomic(using=alias):
                    batch = query.filter(pk__in=ids[offset : offset + 500]).select_for_update()
                    for endpoint in batch:
                        secret = plaintext(endpoint)
                        if (
                            ciphertext(endpoint)
                            and not endpoint.signing_secret_legacy
                            and encrypted_key_id(ciphertext(endpoint))
                            == settings.WEBHOOK_SIGNING_ACTIVE_KEY_ID
                        ):
                            continue
                        # The model writes both encrypted columns atomically and
                        # keeps the receiver key and credential protocol unchanged.
                        endpoint.signing_secret = secret
                        endpoint.save(using=alias, update_fields=["signing_secret"])
                        counts["rewrapped"] += 1
            counts["legacy_rows"] = query.exclude(signing_secret_legacy="").count()
            counts["encrypted_rows"] = query.exclude(
                Q(signing_secret_ciphertext="") & Q(standard_signing_secret_ciphertext="")
            ).count()
        counts["ready_for_strict_reads"] = (
            counts["legacy_rows"] == 0 and counts["invalid_rows"] == 0
        )
        self.stdout.write(json.dumps(counts, sort_keys=True))
