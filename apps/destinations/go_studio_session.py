"""Role-checked native Studio bridge; never issue or expose project API keys."""

import base64
import json
import logging
import re
import time
from hashlib import sha256
from json import loads as _decode_receipt
from urllib.parse import urlsplit
from uuid import UUID

import anyio
import httpx
from asgiref.sync import async_to_sync
from django.conf import settings
from django.db import transaction
from django.http import Http404
from django.shortcuts import get_object_or_404
from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.exceptions import APIException, AuthenticationFailed, PermissionDenied
from rest_framework.response import Response

from apps.controlplane.access import get_project_membership, require_role
from apps.controlplane.authentication import ControlPlaneTokenAuthentication
from apps.controlplane.base import ControlPlaneAuthenticatedView
from apps.controlplane.models import AccountMembership, ControlToken
from apps.events.go_dashboard_replay import locked_replay_project as locked_dashboard_project
from apps.webhooks.models import Endpoint

from .go_test import GoTestThrottle
from .studio_trust import studio_signer as _signer

logger = logging.getLogger(__name__)

CONTRACT = "hookstride.dashboard-studio.v1"
QUICK_WORKFLOW = "destination_quick_test_v1"
_QUICK_PAYLOAD = '{"source":"destination_setup"}'
_PRIVATE_TOTAL_TIMEOUT = 3.0
_headers = {"Cache-Control": "private, no-store"}
_fields = {"request_id", "workflow", "event_type", "payload_json"}


TEST_STUDIO_WORKFLOW = "test_studio_v1"
_max_payload_size = 256 * 1024
_event_type_pattern = re.compile(r"[ -~]{1,160}")
class StudioTextField(serializers.CharField):
    def to_internal_value(self, data):
        if not isinstance(data, str):
            self.fail("invalid")
        return super().to_internal_value(data)


def _invalid_json_constant(_):
    raise ValueError("JSON constants are not supported")


class GoStudioSessionInput(serializers.Serializer):
    request_id = serializers.UUIDField()
    workflow = serializers.ChoiceField(choices=(TEST_STUDIO_WORKFLOW,), required=False)
    event_type = StudioTextField(required=False, trim_whitespace=False, max_length=160)
    payload_json = StudioTextField(
        required=False, trim_whitespace=False, max_length=_max_payload_size,
    )

    def validate(self, attrs):
        if not attrs.get("workflow"):
            if "event_type" in attrs or "payload_json" in attrs:
                raise serializers.ValidationError("Custom fields require the Test Studio workflow.")
            return attrs
        event_type, payload = attrs.get("event_type"), attrs.get("payload_json")
        if not (
            event_type and event_type.strip() and _event_type_pattern.fullmatch(event_type)
        ):
            raise serializers.ValidationError(
                {"event_type": "Enter 1–160 printable ASCII characters."},
            )
        try:
            if payload is None or len(payload.encode("utf-8")) > _max_payload_size:
                raise ValueError("Invalid payload size")
            # The data plane interprets the original bytes, including numeric precision.
            json.loads(
                payload, parse_int=str, parse_float=str, parse_constant=_invalid_json_constant,
            )
        except (ValueError, RecursionError):
            raise serializers.ValidationError(
                {"payload_json": "Enter valid JSON up to 256 KiB."},
            ) from None
        return attrs


class UnconfirmedStudioCommand(Exception):
    """Do not infer non-acceptance from a missing or malformed receipt."""


def _origin():
    raw = getattr(settings, "GO_STUDIO_PRIVATE_ORIGIN", "http://hookstride-go-dashboard:8092")
    parsed = urlsplit(raw)
    if (
        parsed.scheme != "http"
        or parsed.hostname != "hookstride-go-dashboard"
        or parsed.port != 8092
        or parsed.username is not None
        or parsed.password is not None
        or parsed.path not in {"", "/"}
        or parsed.query
        or parsed.fragment
    ):
        raise ValueError("A private Studio origin is required.")
    return raw.rstrip("/")


def _client():
    # Each synchronous bridge invocation has its own asyncio loop/lifetime.
    # Never reuse a pooled AsyncClient across those event loops.
    return httpx.AsyncClient(
        timeout=httpx.Timeout(2.5, connect=0.7),
        follow_redirects=False,
        trust_env=False,
    )


async def _exchange_async(url, headers, body):
    # One cancellable task covers connection, fragmented headers/body and
    # response/client context teardown. No detached worker or retry.
    with anyio.fail_after(_PRIVATE_TOTAL_TIMEOUT):
        async with _client() as client:
            async with client.stream("POST", url, headers=headers, content=body) as reply:
                if (reply.headers.get_list("X-Hookstride-Data-Plane") != ["go"]
                        or reply.headers.get_list("Content-Encoding") not in ([], ["identity"])):
                    raise UnconfirmedStudioCommand
                read = bytearray()
                # A fixed private peer returns small JSON, not compressed responses.
                # Raw chunks avoid buffering/decompressing unbounded content.
                async for part in reply.aiter_raw():
                    if len(read) + len(part) > 8192:
                        raise UnconfirmedStudioCommand
                    read.extend(part)
                receipt = _decode_receipt(read)
                if not isinstance(receipt, dict):
                    raise UnconfirmedStudioCommand
                return reply.status_code, receipt


def _exchange(url, headers, body):
    # DB authorities remain locked in the synchronous Django caller. Only
    # immutable URL/headers/bytes cross this joined async networking boundary.
    return async_to_sync(_exchange_async)(url, headers, body)


def _command(project, destination, *, generation=0, draft=None, quick=False):
    action = ("quick" if quick else "dispatch") if draft is not None else "capability"
    once = int(time.time())
    scope = {
        "project": str(project.pk),
        "workspace": str(project.account_id),
        "destination": str(destination.pk),
        "handoff": str(project.django_admission_epoch),
    }
    wire = {
        **scope,
        "contract": CONTRACT,
        "action": action,
        "generation": generation,
        "issued_at": once,
        "expires_at": once + 20,
    }
    if draft is not None:
        payload = draft["payload_json"]
        wire.update(
            {
                "request_id": str(draft["request_id"]),
                "event_type": draft["event_type"],
                "payload_json": payload,
                "payload_sha256": sha256(payload.encode("utf-8")).hexdigest(),
            }
        )
    stage = "origin"
    try:
        origin = _origin()
        stage = "signer"
        key_id, signer = _signer()
        body = json.dumps(wire, separators=(",", ":"), ensure_ascii=True).encode("ascii")
        signature = base64.urlsafe_b64encode(signer.sign(body)).decode("ascii").rstrip("=")
        stage = "private exchange"
        status, receipt = _exchange(
            f"{origin}/internal/v2/dashboard/studio/{action}/",
            {
                "Content-Type": "application/json",
                "Accept-Encoding": "identity",
                "X-Hookstride-Studio-Key-Id": key_id,
                "X-Hookstride-Studio-Signature": signature,
            },
            body,
        )
        if draft is None and status != 200:
            stage = f"Go HTTP {status}"
            raise UnconfirmedStudioCommand
        stage = "receipt"
        if draft is not None and status == 429:
            return status, {}
        if (
            draft is not None
            and status == 409
            and receipt.get("code") == "IDEMPOTENCY_KEY_CONFLICT"
        ):
            return status, {}
        if (
            status not in ({200, 201} if draft is not None else {200})
            or receipt.get("contract") != CONTRACT
            or any(receipt.get(key) != value for key, value in scope.items())
            or type(receipt.get("generation")) is not int
            or not 0 < receipt["generation"] <= 2**63 - 1
        ):
            raise UnconfirmedStudioCommand
        if draft is not None and (
            receipt["generation"] != generation
            or receipt.get("request_id") != wire["request_id"]
            or receipt.get("event_type") != wire["event_type"]
            or str(UUID(receipt["id"])) != receipt["id"]
        ):
            raise UnconfirmedStudioCommand
        return status, receipt
    except UnconfirmedStudioCommand:
        if draft is None:
            logger.warning("Studio readiness rejected at %s", stage)
        raise
    except (TimeoutError, httpx.HTTPError, RecursionError, KeyError, TypeError, ValueError,
            AttributeError) as exc:
        if draft is None:
            # Exception messages can include the URL or response content.
            logger.warning("Studio readiness failed at %s (%s)", stage, type(exc).__name__)
        raise UnconfirmedStudioCommand from None


def _require_dashboard_session(request, *, locked=False):
    token = request.auth
    if isinstance(token, ControlToken) and locked:
        token.refresh_from_db(fields=["name"])
    if not isinstance(token, ControlToken) or token.name != "Dashboard session":
        raise PermissionDenied("Sign in to the dashboard to send a test.")


class ProjectDeliveryPending(APIException):
    status_code = 503

    def __init__(self):
        super().__init__({
            "code": "PROJECT_DELIVERY_PENDING",
            "detail": "Production delivery setup is pending. No test was sent.",
        })


def _destination(project, destination_id, *, lock=False):
    if project.environment != project.Environment.PRODUCTION:
        raise Http404
    objects = Endpoint.objects.select_for_update() if lock else Endpoint.objects
    destination = get_object_or_404(
        objects,
        pk=destination_id,
        project=project,
        is_active=True,
        transport=Endpoint.Transport.HTTP,
    )
    # Only disclose readiness after the caller's project membership and the
    # destination's exact project scope have been verified.
    if not project.django_admission_epoch:
        raise ProjectDeliveryPending()
    return destination


class GoQuickTestInput(serializers.Serializer):
    request_id = serializers.UUIDField()


class GoStudioSessionView(ControlPlaneAuthenticatedView):
    quick = False
    throttle_classes = [GoTestThrottle]

    @extend_schema(responses={200: dict, 403: dict, 404: dict, 503: dict})
    def get(self, request, project_id, destination_id):
        _require_dashboard_session(request)
        project, membership = get_project_membership(request.user, project_id)
        require_role(membership, AccountMembership.Role.DEVELOPER)
        destination = _destination(project, destination_id)
        account_id, handoff = project.account_id, project.django_admission_epoch
        user_id, token_id = request.user.pk, request.auth.pk
        try:
            _command(project, destination)
        except UnconfirmedStudioCommand:
            return Response(
                {"detail": "Live Studio is not ready for this destination."},
                status=503,
                headers=_headers,
            )
        # The private observation may outlive the original control authority.
        # Re-authenticate the original bearer including current MFA/SAML policy;
        # then recheck the exact role, account, handoff and active destination.
        fresh = ControlPlaneTokenAuthentication().authenticate(request)
        if (fresh is None or (fresh[0].pk, fresh[1].pk) != (user_id, token_id)
                or fresh[1].name != "Dashboard session"):
            raise AuthenticationFailed("The dashboard session changed.")
        project, membership = get_project_membership(fresh[0], project_id)
        require_role(membership, AccountMembership.Role.DEVELOPER)
        if project.account_id != account_id:
            raise Http404
        _destination(project, destination_id)
        if project.django_admission_epoch != handoff:
            return Response(
                {"detail": "Live Studio is not ready for this destination."},
                status=503,
                headers=_headers,
            )
        return Response(
            {
                "project": str(project_id),
                "destination": str(destination_id),
                "authorization": "dashboard_session",
                "workflow": QUICK_WORKFLOW if self.quick else TEST_STUDIO_WORKFLOW,
                "dispatch": "live",
            },
            headers=_headers,
        )

    @extend_schema(
        request=GoStudioSessionInput,
        responses={202: dict, 400: dict, 409: dict, 429: dict, 503: dict}
    )
    @transaction.atomic
    def post(self, request, project_id, destination_id):
        _require_dashboard_session(request)
        if (
            not isinstance(request.data, dict)
            or set(request.data) != ({"request_id"} if self.quick else _fields)
            or "X-Hookstride-Delivery-Key" in request.headers
        ):
            return Response(
                {"detail": "Send a Studio draft using your dashboard session."},
                status=400,
                headers=_headers,
            )
        data = (GoQuickTestInput if self.quick else GoStudioSessionInput)(data=request.data)
        data.is_valid(raise_exception=True)
        draft = data.validated_data
        if self.quick:
            draft = {**draft, "event_type": "webhook.test", "payload_json": _QUICK_PAYLOAD}
        # Reuse only Django's locked membership/session/SAML authority. The
        # replay token and all public project credentials are unrelated.
        project = locked_dashboard_project(request, project_id)
        _require_dashboard_session(request, locked=True)
        destination = _destination(project, destination_id, lock=True)
        try:
            _, capability = _command(project, destination)
            status, receipt = _command(
                project,
                destination,
                generation=capability["generation"],
                draft=draft,
                quick=self.quick,
            )
        except UnconfirmedStudioCommand:
            return Response(
                {
                    "detail": (
                        "Live test confirmation is unavailable. "
                        "Retry the same test or check Delivery Inspector."
                    ),
                },
                status=503,
                headers=_headers,
            )
        if status == 429:
            return Response(
                {"detail": "Event allowance exhausted or test rate limited."},
                status=429,
                headers=_headers,
            )
        if status == 409:
            return Response(
                {
                    "code": "IDEMPOTENCY_KEY_CONFLICT",
                    "detail": "This request ID was already used for a different event.",
                },
                status=409,
                headers=_headers,
            )
        return Response(
            {
                "id": receipt["id"],
                "project": str(project_id),
                "destination": str(destination_id),
                "request_id": str(data.validated_data["request_id"]),
                "workflow": QUICK_WORKFLOW if self.quick else TEST_STUDIO_WORKFLOW,
                "authorization": "dashboard_session",
            },
            status=202,
            headers=_headers,
        )
