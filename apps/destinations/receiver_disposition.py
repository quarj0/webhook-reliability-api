"""An authenticated intent, not a network send or a new event acceptance."""

import hashlib
from datetime import timedelta
from uuid import UUID

import httpx
from django.db import transaction
from django.http import Http404
from django.shortcuts import get_object_or_404
from django.utils import timezone
from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.exceptions import AuthenticationFailed, NotFound
from rest_framework.response import Response
from rest_framework.throttling import UserRateThrottle

from apps.controlplane.access import get_project_membership, require_role
from apps.controlplane.base import ControlPlaneAuthenticatedView
from apps.controlplane.models import AccountMembership, ControlToken, UserMFA
from apps.destinations.models import ReceiverDispositionIntent
from apps.events import go_history
from apps.events.go_dashboard_replay import locked_replay_project
from apps.ingress.models import EndpointDeliveryContract
from apps.security.saml_scope import _validated_saml_scope
from apps.webhooks.models import Endpoint, Project

_FIELDS = {"action", "confirm", "event_id", "request_id", "receiver_generation"}
_CONFIRMATIONS = {"retarget": "send_to_current_receiver", "discard": "discard_accepted_event"}
_NO_STORE = {"Cache-Control": "private, no-store"}


def destination_receiver_fingerprint(endpoint):
    return hashlib.sha256(b"hookstride:retry-receiver:v1\0" + endpoint.url.encode()).digest()


def destination_receiver_auth(endpoint, *, locked=False):
    rows = EndpointDeliveryContract.objects.filter(endpoint_id=endpoint.pk)
    if locked:
        rows = rows.select_for_update()
    return rows.values_list("auth_mode", flat=True).first() or "signed"


def validate_disposition_session(token, membership, *, locked=False):
    """Recheck the verified scoped authorization without storing a bearer token."""
    if (
        token is None
        or token.name != "Dashboard session"
        or token.user_id != membership.user_id
        or not token.is_usable()
        or token.mfa_verified_at is None
        or token.dashboard_without_mfa
        or not membership.is_active
    ):
        raise AuthenticationFailed(
            "Sign in with a verified authenticator to resolve the held delivery."
        )
    require_role(membership, AccountMembership.Role.ADMIN)
    mfa = UserMFA.objects.filter(
        user_id=membership.user_id,
        confirmed_at__isnull=False,
        confirmed_at__lte=token.mfa_verified_at,
    )
    if locked:
        mfa = mfa.select_for_update()
    if mfa.first() is None:
        raise AuthenticationFailed(
            "Sign in with a verified authenticator to resolve the held delivery."
        )
    if token.login_method == ControlToken.LoginMethod.SAML:
        _validated_saml_scope(
            token,
            lock=locked,
            account_id=membership.account_id,
            membership_id=membership.pk,
        )


def read_disposition_hold(project, endpoint, event_id):
    path = f"destinations/{endpoint.pk}/held-events/{event_id}/receiver-disposition/"
    try:
        data = go_history._read_history_response(
            go_history.private_history_v2_url(path),
            None,
            {
                "Authorization": f"Bearer {go_history.project_history_token(project)}",
                "X-Hookstride-Project": str(project.pk),
                "X-Hookstride-Configured-Receiver": destination_receiver_fingerprint(
                    endpoint
                ).hex(),
            },
            event=True,
            canonical=True,
        )
        keys = {
            "project",
            "destination",
            "event",
            "receiver_generation",
            "matches_configured_receiver",
            "destination_active",
            "live_lease",
            "wire_contract_proven",
        }
        if (
            not isinstance(data, dict)
            or set(data) != keys
            or data["project"] != str(project.pk)
            or data["destination"] != str(endpoint.pk)
            or data["event"] != str(event_id)
            or type(data["receiver_generation"]) is not int
            or not 1 <= data["receiver_generation"] < 2**63
            or any(
                type(data[k]) is not bool
                for k in (
                    "matches_configured_receiver",
                    "destination_active",
                    "live_lease",
                    "wire_contract_proven",
                )
            )
        ):
            raise go_history.GoHistoryUnavailable
        return data
    except NotFound:
        raise Http404 from None
    except httpx.HTTPError, ValueError:
        raise go_history.GoHistoryUnavailable from None


def _authorized_endpoint(request, project_id, destination_id, *, locked=False):
    if locked:
        project = locked_replay_project(request, project_id)
        membership = AccountMembership.objects.select_for_update().get(
            account_id=project.account_id,
            user_id=request.user.pk,
            is_active=True,
        )
        token = (
            ControlToken.objects.select_for_update()
            .select_related("user")
            .filter(
                pk=getattr(request.auth, "pk", None),
                user_id=request.user.pk,
            )
            .first()
        )
    else:
        project, membership = get_project_membership(request.user, project_id)
        token = request.auth
    if project.environment != Project.Environment.PRODUCTION or not project.django_admission_epoch:
        raise Http404
    require_role(membership, AccountMembership.Role.ADMIN)
    validate_disposition_session(token, membership, locked=locked)
    endpoints = Endpoint.objects.select_for_update() if locked else Endpoint.objects.all()
    return project, get_object_or_404(
        endpoints,
        pk=destination_id,
        project=project,
        transport=Endpoint.Transport.HTTP,
    )


def _action_payload(value, event_id):
    if not isinstance(value, dict) or set(value) != _FIELDS:
        raise serializers.ValidationError("Provide an exact receiver disposition request.")
    action = value["action"]
    generation = value["receiver_generation"]
    if (
        not isinstance(action, str)
        or action not in _CONFIRMATIONS
        or value["confirm"] != _CONFIRMATIONS[action]
        or value["event_id"] != str(event_id)
        or type(generation) is not int
        or not 1 <= generation < 2**63
        or not isinstance(value["request_id"], str)
    ):
        raise serializers.ValidationError(
            "Confirm the exact action, held event and receiver generation."
        )
    try:
        request_id = UUID(value["request_id"])
        if request_id.version != 4 or str(request_id) != value["request_id"]:
            raise ValueError
    except ValueError:
        raise serializers.ValidationError({"request_id": "Supply a canonical UUIDv4."}) from None
    return action, request_id, generation


def _intent_response(intent):
    return Response(
        {
            "event": str(intent.event_id),
            "destination": str(intent.endpoint_id),
            "request_id": str(intent.request_id),
            "receiver_generation": intent.receiver_generation,
            "action": intent.action,
            "state": intent.state,
            "reason": intent.reason or None,
        },
        status=202 if intent.state == "pending" else 200,
        headers=_NO_STORE,
    )


class ReceiverDispositionThrottle(UserRateThrottle):
    rate = "15/min"
    scope = "receiver-disposition"


class ReceiverDispositionView(ControlPlaneAuthenticatedView):
    throttle_classes = [ReceiverDispositionThrottle]

    @extend_schema(responses={200: dict, 401: dict, 403: dict, 404: dict, 503: dict})
    def get(self, request, project_id, destination_id, event_id):
        project, endpoint = _authorized_endpoint(request, project_id, destination_id)
        data = read_disposition_hold(project, endpoint, event_id)
        available = data["matches_configured_receiver"] and not data["live_lease"]
        return Response(
            {
                "event": data["event"],
                "destination": data["destination"],
                "receiver_generation": data["receiver_generation"],
                "hold_reason": "receiver_identity_changed",
                "wire_contract_proven": data["wire_contract_proven"],
                "destination_active": data["destination_active"],
                "retarget_available": available
                and data["wire_contract_proven"]
                and data["destination_active"],
                "discard_available": available,
            },
            headers=_NO_STORE,
        )

    @extend_schema(
        request=dict, responses={200: dict, 202: dict, 400: dict, 403: dict, 404: dict, 409: dict}
    )
    @transaction.atomic
    def post(self, request, project_id, destination_id, event_id):
        project, endpoint = _authorized_endpoint(request, project_id, destination_id, locked=True)
        action, request_id, expected_generation = _action_payload(request.data, event_id)
        previous = ReceiverDispositionIntent.objects.filter(
            endpoint=endpoint,
            event_id=event_id,
            request_id=request_id,
        ).first()
        if previous is not None:
            if previous.action != action or previous.receiver_generation != expected_generation:
                return Response(
                    {"detail": "Request ID was used for a different action."},
                    status=409,
                    headers=_NO_STORE,
                )
            return _intent_response(previous)
        snapshot = read_disposition_hold(project, endpoint, event_id)
        if (
            snapshot["receiver_generation"] != expected_generation
            or snapshot["live_lease"]
            or not snapshot["matches_configured_receiver"]
            or (
                action == "retarget"
                and (not snapshot["wire_contract_proven"] or not snapshot["destination_active"])
            )
        ):
            return Response(
                {"detail": "The scoped hold is not ready for this action."},
                status=409,
                headers=_NO_STORE,
            )
        now = timezone.now()
        return _intent_response(
            ReceiverDispositionIntent.objects.create(
                endpoint=endpoint,
                event_id=event_id,
                request_id=request_id,
                actor=request.user,
                token=request.auth,
                handoff_epoch=project.django_admission_epoch,
                action=action,
                receiver_generation=expected_generation,
                receiver_digest=destination_receiver_fingerprint(endpoint),
                receiver_auth=destination_receiver_auth(endpoint, locked=True),
                expires_at=now + timedelta(minutes=5),
                check_after=now,
            )
        )
