"""Authorize dashboard probes and delegate the network request to Go."""

import re
from hashlib import sha256

import httpx
from django.conf import settings
from django.core.cache import cache
from django.http import Http404
from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.exceptions import APIException
from rest_framework.response import Response
from rest_framework.throttling import UserRateThrottle

from apps.controlplane.access import get_project_membership, require_role
from apps.controlplane.base import ControlPlaneAuthenticatedView
from apps.controlplane.go_history_key import history_key_digest
from apps.controlplane.models import AccountMembership
from apps.events.go_history import go_api_url
from apps.webhooks.security import validate_public_webhook_url

_client = httpx.Client(timeout=4.5, follow_redirects=False, trust_env=False)
_SERVICE_TOKEN = re.compile(r"whprobe_[0-9a-f]{64}\Z")


class ProbeUnavailable(APIException):
    status_code = 503
    default_detail = "Destination checks are temporarily unavailable. Try again shortly."


def _pilot_probe_enabled(project):
    # The private Go probe authorizes its delivery project, not the history pilot.
    if (
        not settings.GO_DESTINATION_PROBE_ORIGIN
        or str(project.pk) != settings.GO_DELIVERY_PROJECT_ID.lower()
    ):
        return False
    try:
        history_key_digest(settings.GO_DASHBOARD_READ_TOKEN, project.pk)
    except ValueError:
        return False
    return True


def probe_enabled(project):
    return bool(_delegated_probe_token()) or _pilot_probe_enabled(project)


def _delegated_probe_token():
    token = settings.GO_DESTINATION_PROBE_SERVICE_TOKEN
    if settings.GO_DESTINATION_PROBE_ORIGIN and _SERVICE_TOKEN.fullmatch(token):
        return token
    return None


def check_destination(project, url, *, force=False):
    cache_key = f"destination-check:{project.pk}:{sha256(url.encode()).hexdigest()}"
    if not force and cache.get(cache_key) is True:
        return {"reachable": True}
    # Only explicit dashboard checks can use the delegated service. Keep
    # existing synchronous save validation scoped to the pilot.
    pilot = _pilot_probe_enabled(project)
    delegated = _delegated_probe_token() if force and not pilot else None
    token = delegated or settings.GO_DASHBOARD_READ_TOKEN
    try:
        path = "destination-probes/delegated/" if delegated else "destination-probes/"
        if not delegated and not pilot:
            raise ValueError("No destination check credential for project")
        response = _client.post(
            go_api_url(path, base_origin=settings.GO_DESTINATION_PROBE_ORIGIN),
            headers={"Authorization": f"Bearer {token}", "X-Hookstride-Project": str(project.pk)},
            json={"url": url},
        )
        if response.headers.get("X-Hookstride-Data-Plane") != "go":
            raise ValueError("Unexpected destination probe service")
        if response.status_code == 400:
            raise serializers.ValidationError({"url": "Enter a public HTTPS URL on port 443."})
        response.raise_for_status()
        result = response.json()
        reachable = result["reachable"]
        if not isinstance(reachable, bool):
            raise ValueError("Invalid probe response")
    except (httpx.HTTPError, httpx.InvalidURL, ValueError, KeyError, TypeError):
        raise ProbeUnavailable from None
    if reachable:
        cache.set(cache_key, True, timeout=30)
    elif force:
        cache.delete(cache_key)
    result_status = result.get("status")
    return {
        "reachable": reachable,
        "status": result_status if type(result_status) is int else None,
    }


def require_reachable_destination(project, url):
    if _pilot_probe_enabled(project) and not check_destination(project, url)["reachable"]:
        raise serializers.ValidationError({"url": "Hookstride could not reach this receiver."})


class DestinationProbeInput(serializers.Serializer):
    url = serializers.URLField(max_length=500)

    def validate_url(self, value):
        return validate_public_webhook_url(value, resolve_dns=False)


class DestinationProbeThrottle(UserRateThrottle):
    scope = "destination_probe"
    rate = "15/min"


class DestinationProbeView(ControlPlaneAuthenticatedView):
    throttle_classes = [DestinationProbeThrottle]

    @extend_schema(request=DestinationProbeInput, responses={200: dict})
    def post(self, request, project_id):
        project, membership = get_project_membership(request.user, project_id)
        require_role(membership, AccountMembership.Role.DEVELOPER)
        if not probe_enabled(project):
            raise Http404
        data = DestinationProbeInput(data=request.data)
        data.is_valid(raise_exception=True)
        return Response(check_destination(project, data.validated_data["url"], force=True))
