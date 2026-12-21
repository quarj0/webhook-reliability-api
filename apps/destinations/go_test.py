"""Submit a single signed dashboard test to the private Go staging API."""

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
from apps.events.go_history import go_api_url, uses_go_history
from apps.webhooks.models import APIKey, Endpoint

_client = httpx.Client(timeout=4.0, follow_redirects=False, trust_env=False)
_key_pattern = re.compile(r"whrks?_[a-f0-9]{16}_[A-Za-z0-9_-]{43}")


def go_destination_test_available(project):
    return project.environment == project.Environment.PRODUCTION and uses_go_history(project)


class GoTestInput(serializers.Serializer):
    request_id = serializers.UUIDField()


class GoTestThrottle(UserRateThrottle):
    rate = "15/min"


class GoDestinationTestView(ControlPlaneAuthenticatedView):
    throttle_classes = [GoTestThrottle]

    @extend_schema(
        parameters=[
            OpenApiParameter(
                "X-Hookstride-Delivery-Key", str, OpenApiParameter.HEADER, required=True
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

        try:
            response = _client.post(
                go_api_url("events/"),
                headers={
                    "Authorization": f"Bearer {key}",
                    "Idempotency-Key": f"destination-test:{data.validated_data['request_id']}",
                },
                json={
                    "endpoint": str(destination_id),
                    "event_type": "webhook.test",
                    "payload": {"source": "destination_setup"},
                },
            )
            if response.headers.get("X-Hookstride-Data-Plane") == "go":
                if response.status_code in (200, 201):
                    value = response.json()
                    event_id = UUID(value["id"])
                    if UUID(value["endpoint"]) == destination_id:
                        return Response(
                            {"id": str(event_id)}, status=202, headers={"Cache-Control": "no-store"}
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
