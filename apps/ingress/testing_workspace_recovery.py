"""Explicit metadata-only retry and replay rehearsal; never network or billing writes."""

from django.db import transaction
from django.utils import timezone
from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.exceptions import NotFound, PermissionDenied, ValidationError
from rest_framework.response import Response

from apps.billing.workspace_entitlements import effective_resource_plan
from apps.ingress.models import (
    TestingWorkspaceDestination,
    TestingWorkspaceSimulationAttempt,
    TestingWorkspaceSimulationDelivery,
)
from apps.ingress.testing_workspace_api import (
    SIMULATORS,
    TestingWorkspaceView,
    _project,
    _StrictInput,
    _workspace,
)
from apps.ingress.testing_workspace_resources import BoundedTestingJSONParser

RETRYABLE = (429, 500, 503)
MAX_RETRIES = 5
MAX_MANUAL = 20
AUTO_KINDS = ("auto_recovery", "auto_sweep")
AUTO_REPLAY_ON_RECOVERY = "successful_delivery"
AUTO_REPLAY_SCHEDULED = "scheduled_sweeps"
# Existing owner-approved legacy tiers, no Custom or paid activation.
AUTO_LIMITS = {
    "free": (0, ()),
    "flex": (3, (AUTO_REPLAY_ON_RECOVERY,)),
    "team": (10, (AUTO_REPLAY_ON_RECOVERY, AUTO_REPLAY_SCHEDULED)),
}


class RecoveryInput(_StrictInput):
    request_id = serializers.UUIDField()
    kind = serializers.ChoiceField(choices=("retry", "manual", *AUTO_KINDS))
    http_status = serializers.ChoiceField(choices=(200, 202, 400, 401, 429, 500, 503))
    recovery_evidence = serializers.UUIDField(required=False)

    def validate(self, attrs):
        if not attrs["request_id"].int:
            raise ValidationError("Invalid Testing request identity.")
        if ("recovery_evidence" in attrs) != (attrs["kind"] == "auto_recovery"):
            raise ValidationError(
                "Recovery rehearsal requires one successful Testing delivery receipt."
            )
        return attrs


def state(delivery):
    attempts = list(delivery.attempts.order_by("submitted_at", "pk"))
    http_status = attempts[-1].http_status if attempts else delivery.http_status
    # Retry budget is per original simulated event/receiver; replay never resets it.
    retry_count = sum(row.kind == "retry" for row in attempts)
    return {
        "latest_http_status": http_status,
        "status": "simulated_delivered"
        if http_status < 300
        else (
            "simulated_retrying"
            if http_status in RETRYABLE and retry_count < MAX_RETRIES
            else "simulated_failed"
        ),
        "retry_count": retry_count,
        "manual_count": sum(row.kind == "manual" for row in attempts),
        "attempts": [
            {
                "id": row.pk,
                "kind": row.kind,
                "http_status": row.http_status,
                "submitted_at": row.submitted_at,
                "recovery_evidence": row.recovery_evidence,
            }
            for row in attempts
        ],
    }


def result(delivery, *, duplicate=False):
    return {
        "delivery_id": delivery.pk,
        "project_id": delivery.simulation.project_id,
        "environment": "testing",
        "expires_at": delivery.simulation.expires_at,
        "network_sent": False,
        "already_recorded": duplicate,
        **state(delivery),
    }


def policy(project):
    plan = effective_resource_plan(project.account_id)
    max_replays, triggers = AUTO_LIMITS.get(plan, AUTO_LIMITS["free"])
    return {
        "plan": plan,
        "max_retries": MAX_RETRIES,
        "max_manual": MAX_MANUAL,
        "max_auto_per_event": max_replays,
        "auto_triggers": triggers,
    }


class TestingRecoveryView(TestingWorkspaceView):
    parser_classes = [BoundedTestingJSONParser]

    @extend_schema(request=RecoveryInput, responses={200: dict, 201: dict, 409: dict})
    @transaction.atomic
    def post(self, request, workspace_id, project_id, delivery_id):
        workspace, _ = _workspace(request, workspace_id, SIMULATORS)
        project = _project(workspace, project_id)
        now = timezone.now()
        delivery = (
            TestingWorkspaceSimulationDelivery.objects.select_related("simulation")
            .filter(
                pk=delivery_id,
                simulation__project=project,
                simulation__expires_at__gt=now,
            )
            .first()
        )
        if delivery is None:
            raise NotFound()
        form = RecoveryInput(data=request.data)
        form.is_valid(raise_exception=True)
        attrs = form.validated_data
        existing = delivery.attempts.filter(request_id=attrs["request_id"]).first()
        if existing is not None:
            if (
                existing.kind != attrs["kind"]
                or existing.http_status != attrs["http_status"]
                or existing.recovery_evidence != attrs.get("recovery_evidence")
            ):
                return Response({"detail": "Recovery request identifier already used."}, status=409)
            return Response(result(delivery, duplicate=True))
        if not TestingWorkspaceDestination.objects.filter(
            project=project,
            pk=delivery.destination_id,
            is_active=True,
        ).exists():
            raise ValidationError("The exact Testing receiver is unavailable.")
        current = state(delivery)
        kind = attrs["kind"]
        if kind == "retry":
            if current["status"] != "simulated_retrying":
                raise ValidationError("This outcome is not eligible for a simulated retry.")
        else:
            if current["status"] != "simulated_failed":
                raise ValidationError("Only failed simulations can be replayed.")
            if kind == "manual" and current["manual_count"] >= MAX_MANUAL:
                return Response({"detail": "Testing manual rehearsal limit reached."}, status=409)
            if kind in AUTO_KINDS:
                rules = policy(project)
                trigger = (
                    AUTO_REPLAY_ON_RECOVERY if kind == "auto_recovery" else AUTO_REPLAY_SCHEDULED
                )
                if trigger not in rules["auto_triggers"]:
                    raise PermissionDenied("Automatic rehearsal unavailable under current plan.")
                counted = TestingWorkspaceSimulationAttempt.objects.filter(
                    delivery__simulation=delivery.simulation,
                    kind__in=AUTO_KINDS,
                ).count()
                if counted >= rules["max_auto_per_event"]:
                    return Response(
                        {"detail": "Testing automatic rehearsal limit reached."}, status=409
                    )
                if kind == "auto_recovery":
                    proof = (
                        TestingWorkspaceSimulationDelivery.objects.select_related("simulation")
                        .filter(
                            pk=attrs["recovery_evidence"],
                            destination_id=delivery.destination_id,
                            simulation__project=project,
                            simulation__expires_at__gt=now,
                            simulation__submitted_at__gt=(
                                current["attempts"][-1]["submitted_at"]
                                if current["attempts"]
                                else delivery.simulation.submitted_at
                            ),
                            http_status__in=(200, 202),
                        )
                        .exclude(simulation=delivery.simulation)
                        .first()
                    )
                    if proof is None or state(proof)["status"] != "simulated_delivered":
                        raise ValidationError(
                            "Use a later successful simulated receipt for the same receiver."
                        )
        TestingWorkspaceSimulationAttempt.objects.create(
            delivery=delivery,
            submitted_at=now,
            **attrs,
        )
        return Response(result(delivery), status=201)
