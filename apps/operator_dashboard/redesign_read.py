"""Bounded Ops projections of existing records; never expose provider secrets."""

from datetime import UTC, timedelta
from types import SimpleNamespace
from uuid import UUID

from django.conf import settings
from django.db.models import F, OuterRef, Q, Subquery
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import serializers
from rest_framework.response import Response

from apps.billing.workspace_entitlements import workspace_entitlement
from apps.controlplane.models import AccountMembership, ProjectSubscription
from apps.support.api import redact_stored_text
from apps.support.diagnostics import classify_delivery_attempt
from apps.webhooks.models import Account, DeliveryAttempt, Endpoint, Event, Project

from . import go_diagnostics
from .desk import StaffOpsView, page
from .redesign_billing import flagged_refunds, review_projection, with_latest_review


class OpsWorkspacesView(StaffOpsView):
    def get(self, request):
        search = request.query_params.get("q", "").strip()
        if len(search) > 120:
            raise serializers.ValidationError({"q": "Search is too long."})
        rows = Account.objects.order_by("-created_at", "-pk")
        if search:
            rows = rows.filter(Q(slug__iexact=search) | Q(name__iexact=search))
        accounts, next_page = page(rows, request, size=15)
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
            destinations = list(
                Endpoint.objects.filter(
                    project__account=account,
                    project__environment=Project.Environment.PRODUCTION,
                )
                .only("id", "name", "transport", "is_active")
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
                    "plan": entitlement.plan if entitlement else None,
                    "quota": entitlement.monthly_limit if entitlement else None,
                    "accepted": None,
                    "flexCredits": None,
                    "dest": "30+" if len(destinations) > 30 else str(len(destinations)),
                    "status": "active" if account.is_active else "suspended",
                    "projects": [redact_stored_text(project.name) for project in projects[:30]],
                    "projects_truncated": len(projects) > 30,
                    "destinations_truncated": len(destinations) > 30,
                    "destinations": [
                        {
                            "id": str(endpoint.pk),
                            "label": redact_stored_text(endpoint.name),
                            "transport": endpoint.transport,
                            "status": "active" if endpoint.is_active else "paused",
                        }
                        for endpoint in destinations[:30]
                    ],
                }
            )
        return Response({"workspaces": result, "next_page": next_page})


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
                return self._go(request, project, reader)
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
