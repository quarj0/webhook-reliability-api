"""Read-only database gate, not deployment or commercial activation."""

import json
import os
from collections import Counter

from django.core.management.base import BaseCommand, CommandError

from apps.billing.purchase_terms import get_snapshot_terms
from apps.controlplane.models import BillingRecord


class Command(BaseCommand):
    help = (
        "Count direct charges requiring review before an offer change. "
        "Does not attest that checkout writers are paused or drained."
    )

    def handle(self, *args, **options):
        unsettled = Counter()
        malformed = Counter()
        historic_team = 0
        historic_flex_without_grant = 0
        final = {BillingRecord.Status.SUCCEEDED, BillingRecord.Status.REFUNDED}
        records = BillingRecord.objects.filter(provider=BillingRecord.Provider.DIRECT)
        records = records.only(
            "plan_code", "amount_minor", "currency", "purchase_terms",
            "credits_granted", "status",
        )
        for record in records.iterator(chunk_size=2000):
            if record.purchase_terms is None:
                if record.status not in final:
                    unsettled[record.status] += 1
                elif record.plan_code == "team":
                    historic_team += 1
                elif record.plan_code == "flex" and not record.credits_granted:
                    historic_flex_without_grant += 1
            elif get_snapshot_terms(record) is None:
                malformed[record.status] += 1

        custom_plan_config = bool(os.getenv("BILLING_PLANS_JSON", "").strip())
        self.stdout.write(
            json.dumps(
                {
                    "custom_catalog_requires_review": custom_plan_config,
                    "unsnapshotted_unsettled_by_status": dict(unsettled),
                    "invalid_snapshots_by_status": dict(malformed),
                    "historical_team_without_snapshot": historic_team,
                    "historical_flex_without_grant": historic_flex_without_grant,
                    "writer_drain": "requires_independent_evidence",
                    "production_activation_performed": False,
                },
                sort_keys=True,
            )
        )
        if custom_plan_config or unsettled or malformed:
            raise CommandError("Billing ledger or catalog provenance requires review.")
