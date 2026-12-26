"""Mandatory project security policy and bounded, advisory runtime observations."""

from datetime import timedelta

from django.http import Http404
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.exceptions import AuthenticationFailed, ValidationError
from rest_framework.response import Response
from rest_framework.throttling import UserRateThrottle

from apps.controlplane.access import get_project_membership, require_role
from apps.controlplane.authentication import ControlPlaneTokenAuthentication
from apps.controlplane.base import ControlPlaneAuthenticatedView
from apps.controlplane.models import AccountMembership
from apps.events import go_history
from apps.webhooks.models import Project


class DeliverySecurityPostureSerializer(serializers.Serializer):
    project_id = serializers.UUIDField()
    environment = serializers.CharField(help_text="Production only.")
    policy_version = serializers.IntegerField()
    public_destination_policy = serializers.CharField(
        help_text="Required platform policy; not a configurable switch."
    )
    diagnostic_redaction_policy = serializers.CharField(help_text="Always required.")
    runtime_verification = serializers.ChoiceField(
        choices=["not_attested", "recent_worker_observation"],
    )
    observed_at = serializers.DateTimeField(allow_null=True)


class DeliverySecurityPostureThrottle(UserRateThrottle):
    rate = "30/min"
    scope = "delivery-security-posture"


def _recent_observation(project):
    # Only the currently commissioned Production handoff can return evidence.
    # No Go response (including missing, stale or malformed receipts) may grant
    # capability or change the declared platform policy.
    if not project.django_admission_epoch:
        return None
    try:
        value = go_history.delivery_security_observation(
            project, str(project.django_admission_epoch),
        )
    except go_history.GoHistoryUnavailable, ValidationError:
        return None
    if (
        not isinstance(value, dict)
        or set(value) != {"project", "environment", "runtime_verification", "observed_at"}
        or value["project"] != str(project.pk)
        or value["environment"] != "production"
        or value["runtime_verification"] != "recent_worker_observation"
        or not isinstance(value["observed_at"], str)
    ):
        return None
    try:
        observed = parse_datetime(value["observed_at"])
        now = timezone.now()
        if (
            observed is None
            or timezone.is_naive(observed)
            or not now - timedelta(minutes=15)
            <= observed
            <= now + timedelta(seconds=30)
        ):
            return None
    except TypeError, ValueError, OverflowError:
        return None
    return observed.isoformat()


class ProjectDeliverySecurityPostureView(ControlPlaneAuthenticatedView):
    throttle_classes = [DeliverySecurityPostureThrottle]

    @extend_schema(responses={200: DeliverySecurityPostureSerializer})
    def get(self, request, project_id):
        project, membership = get_project_membership(request.user, project_id)
        require_role(membership, AccountMembership.Role.VIEWER)
        if project.environment != Project.Environment.PRODUCTION:
            raise Http404
        if request.query_params:
            raise ValidationError("No delivery posture query parameters are supported.")
        handoff = project.django_admission_epoch
        account_id = project.account_id
        user_id, token_id = request.user.pk, request.auth.pk
        observed = _recent_observation(project)
        if handoff:
            # A bounded private read can outlive the authenticated session.
            # Re-run the original bearer policy (including MFA/SAML wherever
            # available), then the exact account/project membership check.
            fresh = ControlPlaneTokenAuthentication().authenticate(request)
            if fresh is None or (fresh[0].pk, fresh[1].pk) != (user_id, token_id):
                raise AuthenticationFailed("Delivery security session changed.")
            project, membership = get_project_membership(fresh[0], project_id)
            require_role(membership, AccountMembership.Role.VIEWER)
            if (project.account_id != account_id
                    or project.environment != Project.Environment.PRODUCTION):
                raise Http404
            if project.django_admission_epoch != handoff:
                observed = None
        # Required safety policies apply to all plans. An observation denotes
        # one recent ordinary HTTP attempt from a worker that passed the
        # route isolation preflight, not a fleet-wide audit or mTLS proof.
        return Response(
            {
                "project_id": str(project.pk),
                "environment": "production",
                "policy_version": 1,
                "public_destination_policy": "required",
                "diagnostic_redaction_policy": "required",
                "runtime_verification": "recent_worker_observation" if observed else "not_attested",
                "observed_at": observed,
            },
            headers={"Cache-Control": "private, no-store"},
        )
