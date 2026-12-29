"""Read a private workspace metering receipt without changing either ledger."""

import hashlib
import json
from dataclasses import dataclass
from datetime import datetime
from time import monotonic
from uuid import UUID

import httpx
from django.utils import timezone

from apps.billing.models import WorkspaceGoAllocation
from apps.billing.workspace_entitlements import active_paid_subscriptions, flex_credits
from apps.events.go_history import _client, private_history_v2_url, project_history_token
from apps.webhooks.models import Project


@dataclass(frozen=True)
class GoAllowanceObservation:
    allocation_id: UUID
    consumed: int
    observed_at: datetime


def read_workspace_observation(project, allocation):
    """Return the complete exact grant observation, or None without guessing."""
    now = timezone.now()
    if (
        allocation.workspace_id != project.account_id
        or allocation.target_id is None
        or allocation.consumed is not None
        or allocation.refund_seal_requested_at is not None
        or allocation.expires_at <= now
    ):
        return None
    try:
        ids = sorted(str(UUID(value)) for value in allocation.project_ids)
        if not 0 < len(ids) <= 200 or len(set(ids)) != len(ids):
            return None
        scope = Project.objects.filter(
            pk__in=ids,
            account_id=project.account_id,
            environment=Project.Environment.PRODUCTION,
        )
        if scope.count() != len(ids):
            return None
        readers = scope.filter(is_active=True, django_admission_epoch__isnull=False)
        reader = readers.filter(pk=project.pk).first()
        if reader is None:
            return None
        digest = hashlib.sha256("\n".join(ids).encode("ascii")).hexdigest()
        params = {
            "workspace": str(project.account_id),
            "allocation": str(allocation.pk),
            "target": str(allocation.target_id),
            "handoff": str(reader.django_admission_epoch),
            "epoch": str(allocation.epoch),
            "scope_hash": digest,
        }
        token = project_history_token(reader)
        deadline = monotonic() + 3
        with _client.stream(
            "GET",
            private_history_v2_url("workspace-allowance/"),
            params=params,
            headers={"Authorization": f"Bearer {token}", "X-Hookstride-Project": str(reader.pk)},
        ) as response:
            if (
                response.status_code != 200
                or response.headers.get_list("X-Hookstride-Data-Plane") != ["go"]
                or response.headers.get_list("X-Hookstride-Private-History-V2") != ["1"]
            ):
                return None
            content = bytearray()
            for chunk in response.iter_bytes():
                content.extend(chunk)
                if len(content) > 4096 or monotonic() > deadline:
                    return None
            result = json.loads(content)
        if not isinstance(result, dict) or monotonic() > deadline:
            return None
        if (
            set(result)
            != {
                "project",
                "workspace",
                "allocation",
                "target",
                "handoff",
                "epoch",
                "allocated",
                "consumed",
                "month",
                "expires_at",
                "observed_at",
                "scope_hash",
            }
            or result["project"] != str(reader.pk)
            or any(
                result[key] != params[key]
                for key in ("workspace", "allocation", "target", "handoff", "scope_hash")
            )
            or type(result["epoch"]) is not int
            or result["epoch"] != allocation.epoch
            or type(result["allocated"]) is not int
            or result["allocated"] != allocation.units
            or result["month"] != allocation.month.isoformat()
            or datetime.fromisoformat(result["expires_at"]) != allocation.expires_at
            or type(result["consumed"]) is not int
            or not (allocation.observed_consumed or 0)
            <= result["consumed"]
            <= allocation.units
        ):
            return None
        observed_at = datetime.fromisoformat(result["observed_at"])
        if (
            timezone.is_naive(observed_at)
            or abs((timezone.now() - observed_at).total_seconds()) > 10
            or observed_at >= allocation.expires_at
            or (
                allocation.usage_observed_at is not None
                and observed_at < allocation.usage_observed_at
            )
        ):
            return None
        return GoAllowanceObservation(allocation.pk, result["consumed"], observed_at)
    except httpx.HTTPError, httpx.InvalidURL, ValueError, TypeError, KeyError, AttributeError:
        # Historical or partially deployed Go cannot produce a fresh receipt.
        # Do not substitute an inferred value or a public/legacy API.
        return None


def observe_current_workspace(project, period, *, read_target=True):
    """Legacy source permits one open grant per workspace and calendar month."""
    allocations = WorkspaceGoAllocation.objects.filter(
        workspace_id=project.account_id,
        consumed__isnull=True,
    )
    older_open = allocations.exclude(month=period).exists()
    allocation = allocations.filter(month=period).first()
    # An opaque source-contract identity allows the UI to retain a previous
    # fresher observation on transient target failure without combining data
    # from different grants, refunds, rollover or plan windows.
    basis = [str(project.account_id), str(period), older_open]
    basis.append([
        (str(row.pk), row.plan_code, row.status, row.provider, str(row.current_period_end),
         flex_credits(row) if row.plan_code == "flex" else None)
        for row in active_paid_subscriptions(project.account_id)
    ])
    if allocation is not None:
        basis += [
            str(allocation.pk),
            str(allocation.target_id),
            allocation.epoch,
            allocation.units,
            allocation.source,
            str(allocation.subscription_id),
            str(allocation.period_start),
            str(allocation.expires_at),
            allocation.expires_at > timezone.now(),
            allocation.observed_consumed,
            str(allocation.usage_observed_at),
            str(allocation.refund_seal_requested_at),
            sorted(allocation.project_ids)
            if isinstance(allocation.project_ids, list)
            and all(isinstance(item, str) for item in allocation.project_ids)
            else "invalid-scope",
        ]
    else:
        basis.append("no-open-grant")
    identity = hashlib.sha256(json.dumps(basis, separators=(",", ":")).encode()).hexdigest()
    # An unfinished older grant may still belong to a current prepaid period.
    # A current-month observation alone cannot certify the complete allowance.
    if older_open:
        return None, False, identity
    if allocation is None:
        # A source-only workspace has no Go consumption to observe. For a
        # commissioned workspace an absent current source grant is not evidence
        # of zero target usage, unless the exact month's grant was settled.
        commissioned = Project.objects.filter(
            account_id=project.account_id,
            environment=Project.Environment.PRODUCTION,
            is_active=True,
            django_admission_epoch__isnull=False,
        ).exists()
        settled = WorkspaceGoAllocation.objects.filter(
            workspace_id=project.account_id,
            month=period,
            consumed__isnull=False,
        ).exists()
        return None, not commissioned or settled, identity
    receipt = read_workspace_observation(project, allocation) if read_target else None
    return receipt, receipt is not None, identity
