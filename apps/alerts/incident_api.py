"""Canonical v2 owner-scoped incident rule configuration.

This is configuration and state only. Observation ingestion and notification
dispatch are not part of this API.
"""
from django.db import transaction
from django.shortcuts import get_object_or_404
from django.utils import timezone
from drf_spectacular.utils import extend_schema
from rest_framework.exceptions import NotFound, PermissionDenied, ValidationError
from rest_framework.response import Response

from apps.controlplane.access import get_project_membership, require_role
from apps.controlplane.base import ControlPlaneAuthenticatedView
from apps.controlplane.models import AccountMembership
from apps.webhooks.models import Endpoint, Project

from .incident_rules import KIND_MAX, RULE_FIELDS, authority_stamp, locked_scope, valid_rule
from .models import IncidentAlertRule, IncidentAlertState


def snapshot(rule):
    return {
        "id": str(rule.pk), "destination_id": str(rule.destination_id),
        "kind": rule.kind, "revision": rule.revision,
        **{field: getattr(rule, field) for field in RULE_FIELDS},
    }


def reply(data, status=200):
    # Honest separation: a configured rule is not a running external alert.
    return Response({**data, "dispatch_state": "configuration_only"}, status=status,
                    headers={"Cache-Control": "private, no-store"})


class _ProjectIncidentAlertScope(ControlPlaneAuthenticatedView):
    @staticmethod
    def _scope(request, project_id, destination_id):
        project, membership = get_project_membership(request.user, project_id)
        require_role(membership, AccountMembership.Role.OWNER)
        if project.environment != Project.Environment.PRODUCTION:
            raise NotFound()
        destination = get_object_or_404(
            Endpoint, pk=destination_id, project=project, transport=Endpoint.Transport.HTTP,
        )
        return project, destination



class ProjectIncidentAlertRulesView(_ProjectIncidentAlertScope):
    @extend_schema(operation_id="control_v2_incident_alert_rules_list", responses={200: dict})
    def get(self, request, project_id, destination_id):
        project, destination = self._scope(request, project_id, destination_id)
        rows = IncidentAlertRule.objects.filter(project=project, destination=destination)
        return reply({"rules": [snapshot(rule) for rule in rows.order_by("kind")]})


class ProjectIncidentAlertRuleView(_ProjectIncidentAlertScope):
    @extend_schema(operation_id="control_v2_incident_alert_rule_retrieve", responses={200: dict})
    def get(self, request, project_id, destination_id, kind):
        project, destination = self._scope(request, project_id, destination_id)
        if kind not in KIND_MAX:
            raise NotFound()
        rule = IncidentAlertRule.objects.filter(
            project=project, destination=destination, kind=kind,
        ).first()
        return reply({"rule": snapshot(rule) if rule else None})

    @extend_schema(
        operation_id="control_v2_incident_alert_rule_replace",
        request={"application/json": dict}, responses={200: dict, 201: dict, 409: dict},
    )
    @transaction.atomic
    def put(self, request, project_id, destination_id, kind):
        self._scope(request, project_id, destination_id)
        if kind not in KIND_MAX:
            raise NotFound()
        if (
            not isinstance(request.data, dict)
            or set(request.data) != set(RULE_FIELDS) | {"expected_revision"}
            or type(request.data["expected_revision"]) is not int
            or not 0 <= request.data["expected_revision"] < 2**63 - 1
        ):
            raise ValidationError("Provide exactly the rule fields and expected revision.")
        fields = {field: request.data[field] for field in RULE_FIELDS}
        if not valid_rule(kind, fields):
            raise ValidationError(
                "Invalid incident rule thresholds, duration or consecutive windows.",
            )
        scope = locked_scope(project_id, destination_id, request.user.pk)
        if scope is None:
            raise PermissionDenied("Incident rule scope unavailable.")
        project, destination = scope
        stamp = authority_stamp(project, request.user.pk) if destination.is_active else None
        if fields["enabled"] and stamp is None:
            raise ValidationError(
                "An active destination and verified configured alert recipient are required.",
            )
        rule = IncidentAlertRule.objects.select_for_update().filter(
            project=project, destination=destination, kind=kind,
        ).first()
        expected = request.data["expected_revision"]
        if expected != (rule.revision if rule else 0):
            return reply({"detail": "Rule changed. Reload before saving.",
                          "rule": snapshot(rule) if rule else None}, status=409)
        if rule and rule.owner_id == request.user.pk and all(
            getattr(rule, field) == value for field, value in fields.items()
        ):
            return reply({"rule": snapshot(rule)})
        created = rule is None
        if created:
            rule = IncidentAlertRule.objects.create(
                project=project, destination=destination, kind=kind, owner=request.user, **fields,
            )
        else:
            if rule.revision >= 2**63 - 2:
                raise ValidationError("Rule revision exhausted.")
            rule.revision += 1
            rule.owner = request.user
            for field, value in fields.items():
                setattr(rule, field, value)
            rule.observation_due_at = timezone.now()
            rule.observation_claim = None
            rule.save(update_fields=[
                *RULE_FIELDS, "owner", "revision", "updated_at",
                "observation_due_at", "observation_claim",
            ])
        IncidentAlertState.objects.update_or_create(rule=rule, defaults={
            "revision": rule.revision, "authority_stamp": stamp or "",
            "authority_since": rule.updated_at, "last_window_end": None,
            "generation": 0, "active": False, "open_streak": 0, "close_streak": 0,
        })
        return reply({"rule": snapshot(rule)}, status=201 if created else 200)
