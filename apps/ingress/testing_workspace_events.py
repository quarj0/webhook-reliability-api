"""Explicit Testing event simulations: local route evaluation, never network delivery."""

import base64
import hashlib
import hmac
import json
import re
from types import SimpleNamespace

from django.core.exceptions import ImproperlyConfigured
from django.db import transaction
from django.db.models import Q
from django.utils import timezone
from django.views.decorators.debug import sensitive_variables
from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.exceptions import (
    AuthenticationFailed,
    NotFound,
    PermissionDenied,
    ValidationError,
)
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.billing.workspace_entitlements import effective_resource_plan
from apps.controlplane.models import ControlToken, UserPublicIdentity
from apps.ingress.delivery_contracts import render_body
from apps.ingress.models import (
    TestingWorkspaceAPIKey,
    TestingWorkspaceDestination,
    TestingWorkspaceProject,
    TestingWorkspaceRoute,
    TestingWorkspaceSimulation,
    TestingWorkspaceSimulationDelivery,
    TestingWorkspaceSource,
)
from apps.ingress.route_conditions import conditions_match
from apps.ingress.secrets import decrypt_secret
from apps.ingress.testing_workspace_api import (
    SIMULATORS,
    CursorInput,
    TestingWorkspaceView,
    _project,
    _StrictInput,
    _workspace,
)
from apps.ingress.testing_workspace_limits import MAX_READ_PAGE, MAX_RETAINED_PER_PROJECT, RETENTION
from apps.ingress.testing_workspace_recovery import policy, state
from apps.ingress.testing_workspace_resources import (
    BoundedTestingJSONParser,
    TestingCredentialUnavailable,
    destination_context,
)
from apps.ingress.verification import event_pattern_matches
from apps.webhooks.models import Account

MAX_INPUT_BYTES = 32768
MAX_PREVIEW_BYTES = 65536
MAX_MATCHED_DESTINATIONS = 10
EVENT_TYPE = re.compile(r"[A-Za-z0-9._:\-]{1,160}\Z")
TEST_KEY = re.compile(r"whtest_[a-f0-9]{64}\Z")


class RunSimulationInput(_StrictInput):
    request_id = serializers.UUIDField()
    source_id = serializers.UUIDField(required=False)
    destination_id = serializers.UUIDField(required=False)
    event_type = serializers.CharField(max_length=160)
    payload = serializers.JSONField()
    http_status = serializers.ChoiceField(choices=(200, 202, 400, 401, 429, 500, 503), default=200)

    def validate(self, attrs):
        if not attrs["request_id"].int:
            raise ValidationError("Invalid Testing request identity.")
        if bool(attrs.get("source_id")) == bool(attrs.get("destination_id")):
            raise ValidationError("Choose one Testing source or destination.")
        if not EVENT_TYPE.fullmatch(attrs["event_type"]) or not isinstance(attrs["payload"], dict):
            raise ValidationError("Provide a valid event type and JSON object payload.")
        try:
            encoded = json.dumps(attrs["payload"], allow_nan=False, separators=(",", ":")).encode()
        except ValueError, TypeError, UnicodeError:
            raise ValidationError("Invalid JSON payload.") from None
        if len(encoded) > MAX_INPUT_BYTES:
            raise ValidationError("Testing payload exceeds the 32 KiB simulation limit.")
        return attrs


def _outcomes(receipt):
    return [
        {
            "id": row.pk,
            "destination_id": row.destination_id,
            "destination_name": row.destination_name,
            "route_id": row.route_id,
            "http_status": row.http_status,
            "status": (
                "simulated_delivered"
                if row.http_status < 300
                else "simulated_retrying"
                if row.http_status in (429, 500, 503)
                else "simulated_failed"
            ),
            "body_digest": row.body_digest,
            "body_size": row.body_size,
            "recovery": state(row),
        }
        for row in receipt.deliveries.order_by("pk")
    ]


def _receipt(receipt):
    return {
        "id": receipt.pk,
        "project_id": receipt.project_id,
        "environment": "testing",
        "status": "simulated",
        "event_type": receipt.event_type,
        "source_id": receipt.source_id,
        "submitted_at": receipt.submitted_at,
        "expires_at": receipt.expires_at,
        "deliveries": _outcomes(receipt),
    }


def _route_selection(project, attrs):
    if attrs.get("destination_id"):
        target = TestingWorkspaceDestination.objects.filter(
            project=project,
            pk=attrs["destination_id"],
            is_active=True,
        ).first()
        if target is None:
            raise NotFound("No active Testing destination matches.")
        return [(target, None, "envelope", {})]
    source = TestingWorkspaceSource.objects.filter(
        project=project,
        pk=attrs["source_id"],
        is_active=True,
    ).first()
    if source is None:
        raise NotFound("No active Testing source matches.")
    selected = {}
    routes = (
        TestingWorkspaceRoute.objects.filter(
            project=project,
            source=source,
            is_active=True,
            destination__is_active=True,
            destination__project=project,
        )
        .select_related("destination")
        .order_by("id")
    )
    for route in routes:
        if not event_pattern_matches(
            route.event_pattern, attrs["event_type"]
        ) or not conditions_match(
            route.conditions,
            attrs["payload"],
        ):
            continue
        previous = selected.get(route.destination_id)
        if previous and (previous.payload_format, previous.field_map) != (
            route.payload_format,
            route.field_map,
        ):
            raise ValidationError(
                "Multiple matched routes disagree on the receiver transformation."
            )
        selected.setdefault(route.destination_id, route)
    if len(selected) > MAX_MATCHED_DESTINATIONS:
        raise ValidationError("Testing simulation matches too many receivers (maximum 10).")
    return [(r.destination, r.pk, r.payload_format, r.field_map) for r in selected.values()]


@sensitive_variables("key", "decoded", "body")
def _sign(project, destination, event_id, now, body):
    key = decrypt_secret(
        destination.signing_ciphertext, destination_context(project, destination.pk)
    )
    stamp = str(int(now.timestamp()))
    if destination.signing_protocol == "standard":
        decoded = base64.b64decode(key.removeprefix("whsec_"), validate=True)
        if not key.startswith("whsec_") or len(decoded) != 32:
            raise ValueError("Invalid Testing signing credential.")
        mac = hmac.digest(decoded, f"{event_id}.{stamp}.".encode() + body, "sha256")
        return {
            "webhook-id": str(event_id),
            "webhook-timestamp": stamp,
            "webhook-signature": "v1," + base64.b64encode(mac).decode(),
        }
    if destination.signing_protocol != "legacy":
        raise ValueError("Invalid Testing signing protocol.")
    mac = hmac.new(key.encode(), stamp.encode() + b"." + body, "sha256").hexdigest()
    return {"X-Webhook-Timestamp": stamp, "X-Webhook-Signature": "v1=" + mac}


@sensitive_variables("data", "attrs", "body", "preview", "event")
def _run(project, data):
    form = RunSimulationInput(data=data)
    form.is_valid(raise_exception=True)
    attrs = form.validated_data
    fingerprint = hashlib.sha256(
        json.dumps(
            {k: str(v) if k.endswith("_id") else v for k, v in attrs.items() if k != "request_id"},
            sort_keys=True,
            ensure_ascii=True,
            allow_nan=False,
            separators=(",", ":"),
        ).encode()
    ).hexdigest()
    now = timezone.now()
    rows = TestingWorkspaceSimulation.objects.filter(project=project)
    visible = rows.filter(expires_at__gt=now)
    prior = visible.filter(request_id=attrs["request_id"]).first()
    if prior is not None:
        if prior.request_fingerprint != fingerprint:
            return Response(
                {"detail": "Testing request ID is already bound to different data."}, status=409
            )
        # The original ephemeral payload and headers were never retained.
        return Response({"receipt": _receipt(prior), "preview": [], "already_recorded": True})
    if visible.count() >= MAX_RETAINED_PER_PROJECT:
        return Response({"detail": "Testing simulation allowance reached."}, status=429)
    selected = _route_selection(project, attrs)
    rows.filter(expires_at__lte=now).delete()
    receipt = rows.create(
        project=project,
        request_id=attrs["request_id"],
        event_type=attrs["event_type"],
        request_fingerprint=fingerprint,
        source_id=attrs.get("source_id"),
        submitted_at=now,
        expires_at=now + RETENTION,
    )
    event = SimpleNamespace(
        id=receipt.pk, event_type=receipt.event_type, created_at=now, payload=attrs["payload"]
    )
    preview = []
    total = 0
    for destination, route_id, payload_format, field_map in selected:
        try:
            body = render_body(event, payload_format=payload_format, field_map=field_map)
            headers = _sign(project, destination, receipt.pk, now, body)
        except ImproperlyConfigured:
            raise TestingCredentialUnavailable from None
        except ValueError, TypeError, UnicodeError:
            raise ValidationError(
                "Testing receiver transform or signing material is invalid."
            ) from None
        total += len(body)
        if total > MAX_PREVIEW_BYTES:
            raise ValidationError("Rendered Testing output exceeds the total 64 KiB preview limit.")
        TestingWorkspaceSimulationDelivery.objects.create(
            simulation=receipt,
            destination_id=destination.pk,
            destination_name=destination.name,
            route_id=route_id,
            http_status=attrs["http_status"],
            body_digest=hashlib.sha256(body).hexdigest(),
            body_size=len(body),
        )
        preview.append(
            {
                "destination_id": destination.pk,
                "headers": headers,
                "body": body.decode("utf-8"),
                "network_sent": False,
            }
        )
    return Response(
        {"receipt": _receipt(receipt), "preview": preview, "already_recorded": False}, status=201
    )


def _history(project, query, *, include_policy=False):
    serializer = CursorInput(data=query)
    serializer.is_valid(raise_exception=True)
    rows = TestingWorkspaceSimulation.objects.filter(project=project, expires_at__gt=timezone.now())
    after = serializer.validated_data.get("after")
    if after is not None:
        anchor = rows.filter(pk=after).first()
        if anchor is None:
            raise NotFound()
        rows = rows.filter(
            Q(submitted_at__lt=anchor.submitted_at)
            | Q(
                submitted_at=anchor.submitted_at,
                pk__lt=anchor.pk,
            )
        )
    page = list(rows.order_by("-submitted_at", "-pk")[: MAX_READ_PAGE + 1])
    return Response(
        {
            "results": [_receipt(row) for row in page[:MAX_READ_PAGE]],
            "next_after": page[MAX_READ_PAGE - 1].pk if len(page) > MAX_READ_PAGE else None,
            **({"recovery_policy": policy(project)} if include_policy else {}),
        }
    )


class TestingEventSimulationView(TestingWorkspaceView):
    parser_classes = [BoundedTestingJSONParser]

    @extend_schema(request=RunSimulationInput, responses={200: dict, 201: dict, 409: dict})
    @transaction.atomic
    def post(self, request, workspace_id, project_id):
        workspace, _ = _workspace(request, workspace_id, SIMULATORS)
        project = _project(workspace, project_id)
        scope_headers = (
            "X-Hookstride-Studio-Actor", "X-Hookstride-Studio-Workspace",
            "X-Hookstride-Project-Environment",
        )
        if any(key in request.headers for key in scope_headers):
            # A new Studio submission binds its pending identifier to the
            # actual locked session. Legacy clients without a Studio receipt
            # keep their existing project-scoped simulation API contract.
            token = request.auth
            actor = UserPublicIdentity.objects.filter(user_id=request.user.pk).values_list(
                "public_id", flat=True,
            ).first()
            if (
                not isinstance(token, ControlToken) or token.name != "Dashboard session"
                or token.purpose or actor is None
                or request.headers.get(scope_headers[0]) != str(actor)
                or request.headers.get(scope_headers[1]) != str(workspace.pk)
                or request.headers.get(scope_headers[2]) != "v1:testing"
            ):
                raise PermissionDenied("Refresh your dashboard session before simulating.")
        return _run(project, request.data)

    @extend_schema(parameters=[CursorInput], responses={200: dict})
    @transaction.atomic
    def get(self, request, workspace_id, project_id):
        workspace, _ = _workspace(request, workspace_id)
        return _history(_project(workspace, project_id), request.query_params, include_policy=True)


@sensitive_variables("parts", "digest")
def _key_project(request, workspace_id, project_id, scope):
    parts = request.headers.get("Authorization", "").split(" ")
    if len(parts) != 2 or parts[0].lower() != "bearer" or not TEST_KEY.fullmatch(parts[1]):
        raise AuthenticationFailed("Invalid Testing credential.")
    digest = hashlib.sha256(parts[1].encode()).hexdigest()
    # Serialize against project deletion, rotation and revocation. On a
    # foreign scope, a token digest is never sufficient authorization.
    account = (
        Account.objects.select_for_update(no_key=True)
        .filter(
            pk=workspace_id,
            is_active=True,
        )
        .first()
    )
    if account is None or effective_resource_plan(account.pk) == "free":
        raise AuthenticationFailed("Invalid Testing credential.")
    project = (
        TestingWorkspaceProject.objects.select_for_update()
        .filter(
            pk=project_id,
            account=account,
        )
        .first()
    )
    if project is None:
        raise AuthenticationFailed("Invalid Testing credential.")
    key = (
        TestingWorkspaceAPIKey.objects.select_for_update()
        .filter(
            project=project,
            key_hash=digest,
            revoked_at__isnull=True,
            expires_at__gt=timezone.now(),
        )
        .first()
    )
    if key is None:
        raise AuthenticationFailed("Invalid Testing credential.")
    if (
        key.scopes not in (["events:read"], ["events:write"], ["events:read", "events:write"])
        or scope not in key.scopes
    ):
        raise PermissionDenied("Testing credential lacks the requested scope.")
    return project


class TestingKeySimulationView(APIView):
    """Separate credential audience; never accepted by ordinary event admission."""

    authentication_classes = []
    permission_classes = [AllowAny]
    parser_classes = [BoundedTestingJSONParser]

    def finalize_response(self, request, response, *args, **kwargs):
        response = super().finalize_response(request, response, *args, **kwargs)
        response["Cache-Control"] = "private, no-store"
        return response

    def get_authenticate_header(self, request):
        return "Bearer"

    @extend_schema(request=RunSimulationInput, responses={200: dict, 201: dict, 409: dict})
    @transaction.atomic
    def post(self, request, workspace_id, project_id):
        return _run(_key_project(request, workspace_id, project_id, "events:write"), request.data)

    @extend_schema(parameters=[CursorInput], responses={200: dict})
    @transaction.atomic
    def get(self, request, workspace_id, project_id):
        return _history(
            _key_project(request, workspace_id, project_id, "events:read"), request.query_params
        )
