"""Advisory dashboard URL checks through the existing filtered worker."""

from celery.exceptions import CeleryError
from django.conf import settings
from django.core.exceptions import ValidationError
from django.http import Http404
from drf_spectacular.utils import extend_schema
from kombu.exceptions import OperationalError
from redis.exceptions import RedisError
from rest_framework import serializers
from rest_framework.exceptions import APIException
from rest_framework.response import Response
from rest_framework.throttling import UserRateThrottle

from apps.controlplane.access import get_project_membership, require_role
from apps.controlplane.base import ControlPlaneAuthenticatedView
from apps.controlplane.models import AccountMembership

from .filtered_probe import probe_destination_url, seal_probe_url, validate_probe_url


class ProbeUnavailable(APIException):
    status_code = 503
    default_detail = "Destination checks are temporarily unavailable. Try again shortly."


def _check_through_filtered_worker(url):
    try:
        result = probe_destination_url.apply_async(
            args=[seal_probe_url(url)], argsrepr="(<receiver URL>,)", expires=6, retry=False,
        ).get(timeout=6, propagate=False)
    except (CeleryError, OperationalError, RedisError, OSError):
        raise ProbeUnavailable from None
    if not isinstance(result, dict) or result.get("available") is not True:
        raise ProbeUnavailable
    reachable = result.get("reachable")
    if type(reachable) is not bool:
        raise ProbeUnavailable
    status = result.get("status")
    return {"reachable": reachable, "status": status if type(status) is int else None}


class DestinationProbeInput(serializers.Serializer):
    url = serializers.URLField(max_length=500)

    def validate_url(self, value):
        try:
            return validate_probe_url(value)
        except ValidationError as exc:
            raise serializers.ValidationError(exc.messages) from None


class DestinationProbeOutput(serializers.Serializer):
    reachable = serializers.BooleanField()
    status = serializers.IntegerField(allow_null=True)


class DestinationProbeThrottle(UserRateThrottle):
    scope = "destination_probe"
    rate = "15/min"


class DestinationProbeView(ControlPlaneAuthenticatedView):
    throttle_classes = (DestinationProbeThrottle,)

    @extend_schema(request=DestinationProbeInput, responses=DestinationProbeOutput)
    def post(self, request, project_id):
        _, membership = get_project_membership(request.user, project_id)
        require_role(membership, AccountMembership.Role.DEVELOPER)
        if not settings.WEBHOOK_EGRESS_PROXY:
            raise Http404
        data = DestinationProbeInput(data=request.data)
        data.is_valid(raise_exception=True)
        result = _check_through_filtered_worker(data.validated_data["url"])
        return Response(result, headers={"Cache-Control": "no-store"})
