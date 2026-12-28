"""Submit a single signed dashboard test to the private Go staging API."""

import json
import re
from hashlib import sha256
from uuid import UUID

import httpx
from django.http import Http404
from django.shortcuts import get_object_or_404
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import serializers
from rest_framework.response import Response
from rest_framework.throttling import UserRateThrottle

from apps.controlplane.access import get_project_membership, require_role
from apps.controlplane.base import ControlPlaneAuthenticatedView
from apps.controlplane.models import AccountMembership
from apps.events import versioned_control_bridge
from apps.events.go_history import go_api_url, uses_go_history
from apps.webhooks.models import APIKey, Endpoint

_client = httpx.Client(timeout=4.0, follow_redirects=False, trust_env=False)
TEST_STUDIO_WORKFLOW = "test_studio_v1"
_max_payload_size = 256 * 1024
_event_type_pattern = re.compile(r"[ -~]{1,160}")
_key_pattern = re.compile(r"whrks?_[a-f0-9]{16}_[A-Za-z0-9_-]{43}")


def go_destination_test_available(project):
    return project.environment == project.Environment.PRODUCTION and uses_go_history(project)


class StudioTextField(serializers.CharField):
    def to_internal_value(self, data):
        if not isinstance(data, str):
            self.fail("invalid")
        return super().to_internal_value(data)


def _invalid_json_constant(_):
    raise ValueError("JSON constants are not supported")


class GoTestInput(serializers.Serializer):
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


class GoTestThrottle(UserRateThrottle):
    rate = "15/min"


class GoDestinationTestView(ControlPlaneAuthenticatedView):
    throttle_classes = [GoTestThrottle]
    studio = False

    @extend_schema(
        parameters=[
            OpenApiParameter(
                "X-Hookstride-Delivery-Key", str, OpenApiParameter.HEADER, required=False,
                description="Legacy delivery key; not required by versioned dashboard authority."
            )
        ],
        request=GoTestInput,
        responses={202: dict, 400: dict, 409: dict, 429: dict, 503: dict},
    )
    def post(self, request, project_id, destination_id):
        project, member = get_project_membership(request.user, project_id)
        require_role(member, AccountMembership.Role.DEVELOPER)
        if not go_destination_test_available(project):
            raise Http404
        get_object_or_404(
            Endpoint, pk=destination_id, project=project, is_active=True,
            transport=Endpoint.Transport.HTTP,
        )
        data = GoTestInput(data=request.data)
        data.is_valid(raise_exception=True)
        draft = data.validated_data
        studio = draft.get("workflow") == TEST_STUDIO_WORKFLOW
        if studio != self.studio:
            return Response({"detail": "Invalid destination test workflow."}, status=400)
        event_type = draft["event_type"] if studio else "webhook.test"
        payload = draft["payload_json"] if studio else '{"source":"destination_setup"}'
        if versioned_control_bridge.has_source_history(project.account_id):
            receipt = versioned_control_bridge.studio(
                request,project_id,destination_id,studio=studio,request_id=draft["request_id"],
                event_type=event_type,payload_json=payload,
            )
            if studio:
                receipt["workflow"] = TEST_STUDIO_WORKFLOW
            return Response(receipt,status=202,headers={"Cache-Control":"private, no-store"})

        key = request.headers.get("X-Hookstride-Delivery-Key", "")
        record = None
        if _key_pattern.fullmatch(key):
            record = APIKey.objects.filter(
                project=project, key_hash=sha256(key.encode("ascii")).hexdigest()
            ).first()
        if (
            record is None or not record.is_usable()
            or (key.startswith("whrks_") != (record.scopes is not None))
            or (record.scopes is not None and "events:write" not in record.scopes)
        ):
            return Response(
                {"detail": "Enter an active delivery API key for this project."}, status=400
            )

        envelope = (
            '{"endpoint":' + json.dumps(str(destination_id))
            + ',"event_type":' + json.dumps(event_type)
            + ',"payload":' + payload + "}"
        )
        prefix = "test-studio" if studio else "destination-test"
        idempotency_key = f"{prefix}:{draft['request_id']}"
        try:
            response = _client.post(
                go_api_url("events/", version="v2"),
                headers={
                    "Authorization": f"Bearer {key}",
                    "Content-Type": "application/json",
                    "Idempotency-Key": idempotency_key,
                },
                content=envelope.encode("utf-8"),
            )
            if response.headers.get("X-Hookstride-Data-Plane") == "go":
                if response.status_code in (200, 201):
                    value = response.json()
                    event_id = UUID(value["id"])
                    if UUID(value["endpoint"]) == destination_id and (
                        not studio or (
                            value.get("event_type") == event_type
                            and value.get("idempotency_key") in (None, idempotency_key)
                        )
                    ):
                        receipt = {"id": str(event_id)}
                        if studio:
                            receipt.update({
                                "project": str(project_id), "destination": str(destination_id),
                                "request_id": str(draft["request_id"]),
                                "workflow": TEST_STUDIO_WORKFLOW,
                            })
                        return Response(
                            receipt, status=202, headers={"Cache-Control": "private, no-store"},
                        )
                if (
                    response.status_code == 409
                    and response.json().get("code") == "IDEMPOTENCY_KEY_CONFLICT"
                ):
                    return Response(
                        {"code": "IDEMPOTENCY_KEY_CONFLICT",
                         "detail": "This request ID was already used for a different event."},
                        status=409,
                    )
                if response.status_code in (400, 401):
                    return Response(
                        {"detail": "Go is syncing this destination or key. Retry shortly."},
                        status=409,
                    )
                if (
                    response.status_code == 429
                    and response.json().get("code") == "EVENT_QUOTA_EXCEEDED"
                ):
                    return Response(
                        {"detail": "This project has used its event allowance."}, status=429
                    )
        except httpx.HTTPError, httpx.InvalidURL, KeyError, TypeError, ValueError, AttributeError:
            pass
        return Response(
            {"detail": "Go test confirmation is unavailable. Retry with the same request ID."},
            status=503,
        )
