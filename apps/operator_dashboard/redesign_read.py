"""Bounded Ops projections of existing records; never expose provider secrets."""

from datetime import UTC, timedelta
from types import SimpleNamespace
from uuid import UUID

from django.conf import settings
from django.db.models import Exists, F, OuterRef, Q, Subquery, Sum, Value
from django.db.models.functions import Concat
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import serializers
from rest_framework.response import Response

from apps.billing.go_escrow_balances import outstanding_flex_credits
from apps.billing.models import WorkspaceGoAllocation
from apps.billing.workspace_entitlements import (
    active_paid_subscriptions,
    flex_credits,
    workspace_entitlement,
)
from apps.controlplane.models import AccountMembership, ProjectSubscription
from apps.support.api import redact_stored_text
from apps.support.diagnostics import classify_delivery_attempt
from apps.webhooks.models import (
    Account,
    DeliveryAttempt,
    DjangoDeliveryHold,
    Endpoint,
    Event,
    Project,
    UsageMonthly,
)
from apps.webhooks.usage import current_period_start

from . import go_diagnostics
from .desk import StaffOpsView, choice, page
from .fleet_queue import fleet_queue_page
from .go_allowance import workspace_go_allowance
from .models import OpsGoDestinationHoldRequest, OpsGoWorkspaceHoldRequest
from .queue_inventory import queue_inventory
from .redesign_billing import flagged_refunds, review_projection, with_latest_review


class OpsWorkspacesView(StaffOpsView):
    def get(self, request):
        view = choice(request, "view", {"go_allowance"})
        if view == "go_allowance":
            return Response(workspace_go_allowance(request))
        search = request.query_params.get("q", "").strip()
        if len(search) > 120:
            raise serializers.ValidationError({"q": "Search is too long."})
        plan = choice(request, "plan", {"all", "free", "flex", "team"})
        status = choice(request, "status", {"all", "active", "suspended"})
        paid = active_paid_subscriptions(OuterRef("pk"))
        paused_flex = ProjectSubscription.objects.filter(
            project__account_id=OuterRef("pk"),
            project__environment=Project.Environment.PRODUCTION,
            provider=ProjectSubscription.Provider.DIRECT, plan_code="flex",
        )
        rows = Account.objects.annotate(
            ops_hold_version=Subquery(
                DjangoDeliveryHold.objects.filter(workspace_id=OuterRef("pk")).values("pk")[:1],
            ),
            has_team=Exists(paid.filter(plan_code="team")),
            has_flex=Exists(paid.filter(plan_code="flex")) | Exists(paused_flex),
            has_project=Exists(Project.objects.filter(
                account_id=OuterRef("pk"), environment=Project.Environment.PRODUCTION,
            )),
        ).order_by("-created_at", "-pk")
        if search:
            owner_filter = AccountMembership.objects.filter(
                account_id=OuterRef("pk"), is_active=True,
                role=AccountMembership.Role.OWNER, user__is_active=True,
            ).annotate(owner_name=Concat("user__first_name", Value(" "), "user__last_name"))
            rows = rows.filter(
                Q(slug__icontains=search) | Q(name__icontains=search)
                | Exists(owner_filter.filter(owner_name__icontains=search)),
            )
        if status in {"active", "suspended"}:
            rows = rows.filter(is_active=status == "active")
        if plan == "team":
            rows = rows.filter(has_team=True)
        elif plan == "flex":
            rows = rows.filter(has_team=False, has_flex=True)
        elif plan == "free":
            rows = rows.filter(has_project=True, has_team=False, has_flex=False)
        accounts, next_page = page(rows, request, size=15)
        balances = _workspace_metering(accounts)
        result = []
        for account in accounts:
            projects = list(
                Project.objects.filter(
                    account=account,
                    environment=Project.Environment.PRODUCTION,
                )
                .only("id", "name", "account_id")
                .order_by("pk")[:31]
            )
            destination_changes = OpsGoDestinationHoldRequest.objects.filter(
                destination_id=OuterRef("pk"),
            )
            destinations = list(
                Endpoint.objects.filter(
                    project__account=account,
                    project__environment=Project.Environment.PRODUCTION,
                )
                .annotate(
                    ops_hold_version=Subquery(
                        DjangoDeliveryHold.objects.filter(endpoint_id=OuterRef("pk"))
                        .values("pk")[:1],
                    ),
                    latest_go_hold_id=Subquery(
                        destination_changes.filter(fence_confirmed_at__isnull=False)
                        .order_by("-fence_version").values("pk")[:1],
                    ),
                    go_hold_pending=Exists(
                        destination_changes.filter(fence_confirmed_at__isnull=True),
                    ),
                )
                .select_related("project")
                .only("id", "name", "transport", "is_active", "project_id",
                      "project__is_active", "project__django_admission_epoch")
                .order_by("pk")[:31]
            )
            owners = (
                AccountMembership.objects.filter(
                    account=account,
                    is_active=True,
                    role=AccountMembership.Role.OWNER,
                    user__is_active=True,
                )
                .select_related("user")
                .order_by("pk")[:2]
            )
            owners = list(owners)
            entitlement = workspace_entitlement(projects[0]) if projects else None
            usage = balances.get(account.pk)
            credit_balance = None
            if entitlement and entitlement.flex:
                credit_balance = sum(
                    max(0, flex_credits(sub) - outstanding_flex_credits(sub.pk))
                    for sub in entitlement.flex
                )
            hold_version = account.ops_hold_version
            if Project.objects.filter(
                account=account, django_admission_epoch__isnull=False,
            ).exists():
                # A Django hold row is not a Go version. Only a confirmed,
                # still-owned suspension can supply the restore version.
                operation = OpsGoWorkspaceHoldRequest.objects.filter(
                    workspace=account, coordinated_at__isnull=False,
                ).order_by("-go_hold_version").first()
                hold_version = None
                if (
                    operation and not account.is_active and account.ops_hold_version is not None
                    and operation.action == OpsGoWorkspaceHoldRequest.Action.SUSPEND
                    and operation.django_hold_id == account.ops_hold_version
                    and operation.account_activation_revision == account.activation_revision
                ):
                    hold_version = operation.go_hold_version
            result.append(
                {
                    "id": str(account.pk),
                    "name": redact_stored_text(account.name),
                    "slug": account.slug,
                    "owner": (
                        redact_stored_text(owners[0].user.get_full_name()) or None
                        if len(owners) == 1
                        else None
                    ),
                    "plan": (
                        "flex" if entitlement and entitlement.flex_suspended
                        else entitlement.plan if entitlement else None
                    ),
                    "quota": entitlement.monthly_limit if entitlement else None,
                    "accepted": usage,
                    "acceptedWindow": "calendar_month" if usage is not None else None,
                    "flexCredits": credit_balance,
                    "flexCreditScope": "unreserved" if credit_balance is not None else None,
                    "dest": "30+" if len(destinations) > 30 else str(len(destinations)),
                    "status": "active" if account.is_active else "suspended",
                    "opsHoldVersion": hold_version,
                    "projects": [redact_stored_text(project.name) for project in projects[:30]],
                    "projects_truncated": len(projects) > 30,
                    "destinations_truncated": len(destinations) > 30,
                    "destinations": _destination_hold_projection(account, destinations[:30]),
                }
            )
        return Response({"workspaces": result, "next_page": next_page})


def _destination_hold_projection(workspace, destinations):
    # Only the last confirmed operation identifies the Go fence. A pending
    # request is not a pause or release, and it blocks a new resume request.
    latest = OpsGoDestinationHoldRequest.objects.in_bulk([
        endpoint.latest_go_hold_id for endpoint in destinations if endpoint.latest_go_hold_id
    ])
    allocation = None
    if any(endpoint.project.django_admission_epoch for endpoint in destinations):
        now = timezone.now().astimezone(UTC)
        allocation = WorkspaceGoAllocation.objects.filter(
            workspace=workspace, month=now.date().replace(day=1), consumed__isnull=True,
            refund_seal_requested_at__isnull=True, target_id__isnull=False, expires_at__gt=now,
        ).first()
    rows = []
    for endpoint in destinations:
        held = endpoint.ops_hold_version is not None
        version = endpoint.ops_hold_version
        if endpoint.project.django_admission_epoch:
            operation = latest.get(endpoint.latest_go_hold_id)
            # Never expose a Django version for a Go-authoritative project.
            version = None
            held = (
                operation is not None and operation.workspace_id == workspace.pk
                and operation.project_id == endpoint.project_id
                and operation.action == OpsGoDestinationHoldRequest.Action.PAUSE
            )
            if (
                held and not endpoint.go_hold_pending and workspace.is_active
                and endpoint.project.is_active and endpoint.transport == Endpoint.Transport.HTTP
                and allocation is not None and str(endpoint.project_id) in allocation.project_ids
                and operation.allocation_id == allocation.pk
                and operation.allocation_epoch == allocation.epoch
                and operation.target_id == allocation.target_id
                and operation.handoff_epoch == endpoint.project.django_admission_epoch
            ):
                version = operation.fence_version
        rows.append({
            "id": str(endpoint.pk),
            "label": redact_stored_text(endpoint.name),
            "transport": endpoint.transport,
            "status": "active" if endpoint.is_active and not held else "paused",
            "opsHoldVersion": version,
        })
    return rows


def _workspace_metering(accounts):
    account_ids = [account.pk for account in accounts]
    period = current_period_start()
    # Current open Go allocations are not represented by the settled usage rows.
    # Legacy Go pilot counts are also outside this projection. Suppress rather
    # than mislabel a partial count, even if this month's local counter is zero.
    open_allocations = WorkspaceGoAllocation.objects.filter(
        workspace_id=OuterRef("project__account_id"), month=period, consumed__isnull=True,
    )
    usage = UsageMonthly.objects.filter(
        project__account_id__in=account_ids, period_start=period,
        project__environment=Project.Environment.PRODUCTION,
    ).filter(~Exists(open_allocations))
    if pilot := settings.GO_DASHBOARD_PROJECT_ID:
        try:
            pilot_id = UUID(pilot)
        except ValueError:
            return {}
        usage = usage.exclude(
            project__account_id__in=Project.objects.filter(pk=pilot_id).values("account_id"),
        )
    rows = usage.values("project__account_id").annotate(
        total=Sum(F("events_ingested") + F("go_events_ingested")),
    )
    return {row["project__account_id"]: row["total"] for row in rows}


class OpsBillingView(StaffOpsView):
    def get(self, request):
        excluded = settings.HOOKSTRIDE_OPS_TEST_WORKSPACE_IDS
        if excluded is None:
            return Response({"detail": "Billing report is unavailable."}, status=503)
        now = timezone.now()
        refunds = (
            with_latest_review(flagged_refunds()).order_by("-updated_at", "-pk")
            .annotate(
                workspace_name=F("billing_record__subscription__project__account__name"),
            )
            .values(
                "id", "amount_minor", "currency", "status", "updated_at", "workspace_name",
                "review_version", "review_provider_updated_at", "review_status",
                "review_note", "review_updated_at",
            )
        )
        rows, next_page = page(refunds, request)
        expiring = list(
            ProjectSubscription.objects.filter(
                provider=ProjectSubscription.Provider.DIRECT,
                plan_code="team",
                status=ProjectSubscription.Status.ACTIVE,
                project__is_active=True,
                project__account__is_active=True,
                project__environment=Project.Environment.PRODUCTION,
                current_period_end__gt=now,
                current_period_end__lte=now + timedelta(days=7),
            )
            .exclude(project__account_id__in=excluded)
            .order_by("current_period_end", "pk")
            .values("id", "project__account__name", "current_period_end")[:31]
        )
        return Response(
            {
                "refunds": [
                    {
                        "ws": redact_stored_text(row["workspace_name"]),
                        "ref": str(row["id"]),
                        "amount": row["amount_minor"],
                        "currency": row["currency"],
                        "reason": "Provider refund needs reconciliation.",
                        "providerStatus": row["status"],
                        **review_projection(row),
                    }
                    for row in rows
                ],
                "next_page": next_page,
                "expiring": [
                    {
                        "id": str(row["id"]),
                        "ws": redact_stored_text(row["project__account__name"]),
                        "expires": row["current_period_end"],
                        "ev24h": None,
                        "risk": None,
                    }
                    for row in expiring[:30]
                ],
                "expiring_truncated": len(expiring) > 30,
            }
        )


class OpsDeliveryView(StaffOpsView):
    def get(self, request):
        view = choice(request, "view", {"polling", "queue", "queue_inventory", "go_fleet_queue"})
        if view == "go_fleet_queue":
            return Response(fleet_queue_page(request))
        if view == "queue_inventory":
            return Response(queue_inventory(request))
        project = None
        if project_id := request.query_params.get("project"):
            try:
                project_id = UUID(project_id)
            except ValueError:
                raise serializers.ValidationError({"project": "Invalid project ID."}) from None
            project = get_object_or_404(
                Project.objects.select_related("account"),
                pk=project_id, environment=Project.Environment.PRODUCTION,
            )
            if reader := go_diagnostics.reader_for(project):
                if view == "polling":
                    return Response(go_diagnostics.polling_groups(
                        reader, project, request.query_params.get("destination", ""),
                        request.query_params.get("after", ""),
                    ))
                if view == "queue":
                    return Response(go_diagnostics.queue_snapshot(reader, project))
                return self._go(request, project, reader)
        if view == "queue":
            raise serializers.ValidationError({"project": "Choose a Go-authoritative project."})
        if view == "polling":
            raise serializers.ValidationError({"project": "Choose a Go-authoritative project."})
        latest = DeliveryAttempt.objects.filter(event_id=OuterRef("pk")).order_by("-attempt_number")
        events = Event.objects.filter(
            status=Event.Status.FAILED,
            created_at__gte=timezone.now() - timedelta(days=7),
            endpoint__project__environment=Project.Environment.PRODUCTION,
            endpoint__project__django_admission_epoch__isnull=True,
        )
        pilot = settings.GO_DASHBOARD_PROJECT_ID
        if project:
            events = events.filter(endpoint__project=project)
        if pilot:
            events = events.exclude(endpoint__project_id=pilot)
        events = (
            events.annotate(
                failed_at=Subquery(latest.values("created_at")[:1]),
                http_status=Subquery(latest.values("status_code")[:1]),
            )
            .order_by("-created_at", "-pk")
            .values(
                "id",
                "event_type",
                "attempt_count",
                "failed_at",
                "http_status",
                "last_error",
                "endpoint__transport",
                "endpoint__name",
                "endpoint__project__account__name",
                "endpoint__project__account__slug",
            )
        )
        rows, next_page = page(events, request)
        return Response(
            {
                "failedDeliveries": [
                    {
                        "eventId": str(row["id"]),
                        "ws": redact_stored_text(row["endpoint__project__account__name"]),
                        "slug": row["endpoint__project__account__slug"],
                        "destination": redact_stored_text(row["endpoint__name"]),
                        "transport": row["endpoint__transport"],
                        "eventType": redact_stored_text(row["event_type"]),
                        "statusCode": row["http_status"],
                        "attempts": row["attempt_count"],
                        "lastError": classify_delivery_attempt(
                            row["http_status"], row["last_error"]
                        ),
                        "failedAt": row["failed_at"],
                        "state": "failed",
                    }
                    for row in rows
                ],
                "next_page": next_page,
                "data_source": "django",
                "coverage": {"go": False, "polling": False, "django_days": 7},
                "pollingStreams": [],
            }
        )


    def _go(self, request, project, reader):
        lower = (timezone.now().astimezone(UTC) - timedelta(days=6)).replace(
            hour=0, minute=0, second=0, microsecond=0,
        )
        raw_page = request.query_params.get("page", "1")
        if not raw_page.isascii() or not raw_page.isdecimal() or len(raw_page) > 4:
            raise serializers.ValidationError({"page": "Invalid page."})
        page_number = int(raw_page)
        if not 1 <= page_number <= 1000:
            raise serializers.ValidationError({"page": "Invalid page."})
        upstream = SimpleNamespace(
            query_params={
                "status": "failed", "from_date": lower.date().isoformat(), "page": raw_page,
            },
            build_absolute_uri=lambda: "https://ops.hookstride.com/internal/operator/delivery/",
        )
        records = reader.event_page(upstream, project, 20)
        if not isinstance(records, dict):
            raise go_diagnostics.HistoryUnavailable
        events = records.get("results")
        if not isinstance(events, list) or len(events) > 20:
            raise go_diagnostics.HistoryUnavailable
        rows = []
        endpoint_ids = []
        for event in events:
            data = go_diagnostics.event_summary(event)
            if (
                data["status"] != "failed" or data["created_at"] is None
                or data["created_at"] < lower or data["attempt_count"] is None
            ):
                raise go_diagnostics.HistoryUnavailable
            try:
                endpoint_id = UUID(event["endpoint"])
            except (KeyError, ValueError, AttributeError, TypeError):
                raise go_diagnostics.HistoryUnavailable from None
            endpoint_ids.append(endpoint_id)
            rows.append((data, event, endpoint_id))
        endpoints = Endpoint.objects.filter(project=project).in_bulk(endpoint_ids)
        if len(endpoints) != len(set(endpoint_ids)):
            raise go_diagnostics.HistoryUnavailable
        return Response({
            "failedDeliveries": [
                {
                    "eventId": data["id"],
                    "ws": redact_stored_text(project.account.name),
                    "slug": project.account.slug,
                    "destination": redact_stored_text(endpoints[endpoint_id].name),
                    "transport": endpoints[endpoint_id].transport,
                    "eventType": redact_stored_text(event.get("event_type", "")),
                    "statusCode": None,
                    "attempts": data["attempt_count"],
                    "lastError": classify_delivery_attempt(None, event.get("last_error")),
                    "failedAt": None,
                    "state": "failed",
                }
                for data, event, endpoint_id in rows
            ],
            "next_page": page_number + 1 if records.get("next") and page_number < 1000 else None,
            "data_source": "go",
            "coverage": {"go": True, "polling": False, "django_days": 0, "go_days": 7},
            "pollingStreams": [],
        })
