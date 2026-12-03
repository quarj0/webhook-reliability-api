"""Typed Support actions delegated to the dashboard's existing business handlers.

The outer Support views authenticate the same Control token as these handlers.
Targets, methods and body fields are fixed here; model text cannot select a URL,
credential, billing operation or arbitrary API method.
"""

import uuid
from dataclasses import dataclass

from django.conf import settings
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework.exceptions import PermissionDenied, ValidationError

from apps.alerts.api import ProjectFailureAlertsView, ProjectFailureAlertTestView
from apps.billing.workspace_entitlements import workspace_project_allowance
from apps.controlplane.access import get_project_membership, require_role
from apps.controlplane.models import AccountMembership, WorkspaceInvitation
from apps.controlplane.serializers import ProjectCreateSerializer, ProjectUpdateSerializer
from apps.destinations.api_views import DestinationDeliveryContractView
from apps.events.api_views import ProjectEventReplayView
from apps.events.delivery_plane import require_django_delivery
from apps.ingress.control_api import BindingInput, IncomingBindingsView
from apps.ingress.models import EndpointDeliveryContract, IncomingSource
from apps.ingress.serializers import EndpointDeliveryContractSerializer
from apps.projects.api_views import ProjectDetailView, ProjectListCreateView
from apps.webhooks.models import Endpoint, Event, Project
from apps.webhooks.tasks import deliver_event
from apps.webhooks.usage import consume_event_quota
from apps.workspaces.api_views import (
    InviteSerializer,
    MemberUpdateSerializer,
    WorkspaceMemberView,
    WorkspaceResendInvitationView,
    WorkspaceRevokeInvitationView,
    WorkspaceTeamView,
)

ACTION_ROLES = {
    "project.create": AccountMembership.Role.ADMIN,
    "project.configure": AccountMembership.Role.ADMIN,
    "destination.delivery": AccountMembership.Role.DEVELOPER,
    "binding.create": AccountMembership.Role.DEVELOPER,
    "event.test": AccountMembership.Role.DEVELOPER,
    "event.replay": AccountMembership.Role.DEVELOPER,
    "team.invite": AccountMembership.Role.ADMIN,
    "team.member": AccountMembership.Role.ADMIN,
    "team.resend": AccountMembership.Role.ADMIN,
    "team.revoke": AccountMembership.Role.ADMIN,
    "alerts.update": AccountMembership.Role.OWNER,
    "alerts.test": AccountMembership.Role.OWNER,
}
INGRESS_ACTIONS = {"destination.delivery", "binding.create"}


def _fields(payload, allowed, *, required=None):
    if not isinstance(payload, dict) or set(payload) - set(allowed):
        raise ValidationError("Unexpected action fields.")
    if required is not None and not set(required) <= set(payload):
        raise ValidationError("Missing action fields.")


def _validated(serializer, payload):
    instance = serializer(data=payload)
    instance.is_valid(raise_exception=True)
    return instance.validated_data


def authorize(user, project, action, payload):
    if action not in ACTION_ROLES:
        raise ValidationError("Unsupported action.")
    if action in INGRESS_ACTIONS and not settings.WEBHOOK_INGRESS_ENABLED:
        raise ValidationError("Incoming delivery configuration is unavailable.")
    if action == "project.create":
        _fields(payload, {"account_id", "name", "slug"}, required={"account_id", "name"})
        data = _validated(ProjectCreateSerializer, payload)
        member = get_object_or_404(
            AccountMembership,
            user=user,
            account_id=data["account_id"],
            is_active=True,
            account__is_active=True,
        )
    else:
        _, member = get_project_membership(user, project.pk)
    require_role(member, ACTION_ROLES[action])
    return member


@dataclass(frozen=True)
class Plan:
    preview: dict
    view: type | None = None
    method: str = "post"
    kwargs: dict | None = None
    body: dict | None = None


class ActionRequest:
    """Same authenticated principal; only typed action data/method is replaced."""

    def __init__(self, original, data, method):
        self.original = original
        self.data = data
        self.method = method.upper()

    def __getattr__(self, name):
        return getattr(self.original, name)


def plan(user, project, action, payload, *, lock=False):
    member = authorize(user, project, action, payload)
    payload = dict(payload)
    for field in {"destination_id", "event_id", "member_id", "invite_id"} & set(payload):
        try:
            payload[field] = uuid.UUID(str(payload[field]))
        except ValueError, TypeError, AttributeError:
            raise ValidationError("Invalid resource identifier.") from None
    if lock and action == "project.configure" and project is not None:
        project = Project.objects.select_for_update().get(pk=project.pk)

    def rows(model):
        return model.objects.select_for_update() if lock else model.objects.all()

    project_kwargs = {"project_id": project.pk} if project else {}
    if action == "project.create":
        data = _validated(ProjectCreateSerializer, payload)
        if Project.objects.filter(account_id=member.account_id, slug=data["slug"]).exists():
            raise ValidationError("A project with this slug already exists.")
        allowance = workspace_project_allowance(member.account_id)
        if not allowance.can_create:
            raise PermissionDenied({
                "detail": "This workspace has reached its active project limit.",
                "code": (
                    "FREE_PROJECT_LIMIT" if allowance.plan == "free" else "WORKSPACE_PROJECT_LIMIT"
                ),
            })
        return Plan(
            {
                "workspace": member.account.name,
                "name": data["name"],
                "slug": data["slug"],
                "plan": "free",
            },
            ProjectListCreateView,
            body=data,
        )
    if action == "project.configure":
        _fields(
            payload,
            {"name", "slug", "expected_name", "expected_slug"},
            required={"expected_name", "expected_slug"},
        )
        if project.name != payload["expected_name"] or project.slug != payload["expected_slug"]:
            raise ValidationError("Project details changed. Review again.")
        data = _validated(
            ProjectUpdateSerializer, {k: v for k, v in payload.items() if k in {"name", "slug"}}
        )
        return Plan(
            {"current_name": project.name, "current_slug": project.slug, **data},
            ProjectDetailView,
            "patch",
            project_kwargs,
            data,
        )
    if action in {"event.test", "event.replay"}:
        require_django_delivery(project.pk)
        field = "destination_id" if action == "event.test" else "event_id"
        _fields(payload, {field}, required={field})
        if action == "event.test":
            endpoint = get_object_or_404(
                Endpoint, pk=payload[field], project=project, is_active=True
            )
            return Plan(
                {
                    "destination": endpoint.name,
                    "event_type": "webhook.test",
                    "event_units": 1,
                    "effect": "Send one signed test using existing destination credentials.",
                },
                body={"endpoint": endpoint},
            )
        event = get_object_or_404(
            Event.objects.select_related("endpoint"), pk=payload[field], endpoint__project=project
        )
        if event.status not in {Event.Status.DELIVERED, Event.Status.FAILED}:
            raise ValidationError("Only delivered or failed events can be replayed.")
        return Plan(
            {
                "event_id": str(event.pk),
                "event_type": event.event_type,
                "destination": event.endpoint.name,
                "event_units": 1,
                "effect": "Send the stored event again; receivers must handle duplicates.",
            },
            ProjectEventReplayView,
            kwargs={**project_kwargs, "event_id": event.pk},
            body={},
        )
    if action == "binding.create":
        _fields(
            payload,
            {"source", "endpoint", "reference"},
            required={"source", "endpoint", "reference"},
        )
        data = _validated(BindingInput, payload)
        source = get_object_or_404(
            IncomingSource, pk=data["source"], project=project, routing="reference"
        )
        endpoint = get_object_or_404(Endpoint, pk=data["endpoint"], project=project, is_active=True)
        return Plan(
            {"source": source.name, "destination": endpoint.name, "reference": data["reference"]},
            IncomingBindingsView,
            kwargs=project_kwargs,
            body=data,
        )
    if action == "destination.delivery":
        _fields(
            payload,
            {
                "destination_id",
                "payload_format",
                "field_map",
                "expected_payload_format",
                "expected_field_map",
            },
            required={
                "destination_id",
                "payload_format",
                "field_map",
                "expected_payload_format",
                "expected_field_map",
            },
        )
        endpoint = get_object_or_404(rows(Endpoint), pk=payload["destination_id"], project=project)
        contract = rows(EndpointDeliveryContract).filter(endpoint=endpoint).first()
        if (
            getattr(contract, "payload_format", "envelope") != payload["expected_payload_format"]
            or getattr(contract, "field_map", {}) != payload["expected_field_map"]
        ):
            raise ValidationError("Delivery settings changed. Review again.")
        data = {"payload_format": payload["payload_format"], "field_map": payload["field_map"]}
        serializer = EndpointDeliveryContractSerializer(
            instance=contract, data=data, partial=contract is not None
        )
        serializer.is_valid(raise_exception=True)
        return Plan(
            {
                "destination": endpoint.name,
                **data,
                "authentication": "Existing credentials and authentication mode are preserved.",
            },
            DestinationDeliveryContractView,
            kwargs={**project_kwargs, "destination_id": endpoint.pk},
            body=data,
        )
    if action == "team.invite":
        _fields(payload, {"email", "role"}, required={"email", "role"})
        data = _validated(InviteSerializer, payload)
        if (
            data["role"] == AccountMembership.Role.ADMIN
            and member.role != AccountMembership.Role.OWNER
        ):
            raise PermissionDenied("Only the owner may invite admins.")
        return Plan(
            {**data, "effect": "Email a workspace invitation."},
            WorkspaceTeamView,
            kwargs={"account_id": project.account_id},
            body=data,
        )
    if action == "team.member":
        _fields(
            payload,
            {"member_id", "action", "role", "expected_role"},
            required={"member_id", "action", "expected_role"},
        )
        target = get_object_or_404(
            rows(AccountMembership).select_related("user"),
            pk=payload["member_id"],
            account=project.account,
            is_active=True,
        )
        data = _validated(
            MemberUpdateSerializer, {k: v for k, v in payload.items() if k in {"action", "role"}}
        )
        if target.role != payload["expected_role"]:
            raise ValidationError("Membership changed. Review again.")
        if target.role == AccountMembership.Role.OWNER:
            raise PermissionDenied(
                "Use the protected ownership-transfer flow for the workspace owner."
            )
        if member.role != AccountMembership.Role.OWNER and (
            target.role == AccountMembership.Role.ADMIN
            or data.get("role") == AccountMembership.Role.ADMIN
        ):
            raise PermissionDenied("Only owners may manage admins.")
        if data["action"] == "role" and "role" not in data:
            raise ValidationError("Choose a role.")
        return Plan(
            {"member": target.user.email, "current_role": target.role, **data},
            WorkspaceMemberView,
            kwargs={"account_id": project.account_id, "member_id": target.pk},
            body=data,
        )
    if action in {"team.resend", "team.revoke"}:
        _fields(
            payload,
            {"invite_id", "expected_email", "expected_role"},
            required={"invite_id", "expected_email", "expected_role"},
        )
        invitation = get_object_or_404(
            rows(WorkspaceInvitation),
            pk=payload["invite_id"],
            account=project.account,
            accepted_at__isnull=True,
            revoked_at__isnull=True,
        )
        if (
            invitation.email != payload["expected_email"]
            or invitation.role != payload["expected_role"]
        ):
            raise ValidationError("Invitation changed. Review again.")
        if (
            action == "team.resend"
            and invitation.role == AccountMembership.Role.ADMIN
            and member.role != AccountMembership.Role.OWNER
        ):
            raise PermissionDenied("Only owners may resend admin invitations.")
        if action == "team.resend" and invitation.expires_at <= timezone.now():
            raise ValidationError("This invitation has expired.")
        view = (
            WorkspaceResendInvitationView
            if action == "team.resend"
            else WorkspaceRevokeInvitationView
        )
        return Plan(
            {
                "email": invitation.email,
                "role": invitation.role,
                "effect": "Send a new invitation email."
                if action == "team.resend"
                else "Revoke the pending invitation.",
            },
            view,
            kwargs={"account_id": project.account_id, "invite_id": invitation.pk},
            body={},
        )
    if action == "alerts.update":
        _fields(payload, {"enabled", "expected_enabled"}, required={"enabled", "expected_enabled"})
        current = ProjectFailureAlertsView().get(ActionRequestUser(user), project.pk).data
        if type(payload["enabled"]) is not bool or type(payload["expected_enabled"]) is not bool:
            raise ValidationError("Use true or false for alert status.")
        if current["enabled"] != payload["expected_enabled"]:
            raise ValidationError("Alert preferences changed. Review again.")
        return Plan(
            {"enabled": payload["enabled"], "recipient": user.email},
            ProjectFailureAlertsView,
            "put",
            project_kwargs,
            {"enabled": payload["enabled"]},
        )
    if action == "alerts.test":
        _fields(payload, set())
        return Plan(
            {"effect": "Queue a test failure-alert email for the verified workspace owner."},
            ProjectFailureAlertTestView,
            kwargs=project_kwargs,
            body={},
        )
    raise ValidationError("Unsupported action.")


class ActionRequestUser:
    def __init__(self, user):
        self.user = user


def perform(request, project, action, payload):
    selected = plan(request.user, project, action, payload, lock=True)
    if action == "event.test":
        # Confirmation holds a database transaction and consumes approval once.
        # No raw API key is needed: user role authorizes the operation and the
        # normal worker uses the destination's existing encrypted signing key.
        from django.db import transaction

        consume_event_quota(project)
        event = Event.objects.create(
            endpoint=selected.body["endpoint"],
            event_type="webhook.test",
            payload={"message": "Hookstride Support delivery test", "source": "support"},
        )
        transaction.on_commit(lambda: deliver_event.delay(str(event.pk)), robust=True)
        return {"id": str(event.pk), "status": event.status, "event_units": 1}
    response = getattr(selected.view(), selected.method)(
        ActionRequest(request, selected.body or {}, selected.method),
        **(selected.kwargs or {}),
    )
    if response.status_code >= 400:
        raise ValidationError(response.data)
    if action == "event.replay":
        return {"id": str(response.data["id"]), "status": response.data["status"], "event_units": 1}
    # All delegated handlers have reviewed, non-secret response schemas.
    return response.data
