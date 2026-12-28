"""Scope-safe desired source state and data-plane acknowledgement."""

from copy import copy

from django.contrib.auth import get_user_model
from django.core.exceptions import ImproperlyConfigured
from django.db import transaction
from django.db.models.deletion import ProtectedError
from django.shortcuts import get_object_or_404
from django.utils.dateparse import parse_datetime
from drf_spectacular.utils import extend_schema
from rest_framework import serializers, status
from rest_framework.exceptions import AuthenticationFailed, ValidationError
from rest_framework.response import Response

from apps.billing.ingress_capacity import require_ingress_slot
from apps.controlplane.access import require_role
from apps.controlplane.authentication import ControlPlaneTokenAuthentication
from apps.controlplane.base import ControlPlaneAuthenticatedView
from apps.controlplane.go_inbound_sync import (
    MANAGED_ROUTE_FIELDS,
    managed_route_payload,
    managed_route_rows,
)
from apps.controlplane.models import AccountMembership, ControlToken
from apps.events import go_history
from apps.ingress.control_api import (
    _project,
    _require_native_credential,
    shopify_ingest_origin,
    shopify_setup_available,
)
from apps.ingress.models import IncomingSource
from apps.ingress.native_setup import NATIVE_SETUP_PROVIDERS
from apps.webhooks.models import Account, Project


class SourceStateInput(serializers.Serializer):
    is_active = serializers.BooleanField()

    def to_internal_value(self, data):
        if (
            not isinstance(data, dict) or set(data) != {"is_active"}
            or type(data["is_active"]) is not bool
        ):
            raise ValidationError({"is_active": "Supply an explicit boolean."})
        return super().to_internal_value(data)


def _observe(project, source):
    if not source.uses_go:
        return ("active" if source.is_active else "paused"), None
    try:
        data = go_history._read(project, f"inbound-sources/{source.pk}/state/")
        if (
            data.get("project") != str(project.pk) or data.get("source") != str(source.pk)
            or any(type(data.get(key)) is not bool for key in (
                "published", "paused", "has_history",
            ))
            or (data["published"] and data["paused"])
        ):
            raise ValueError
        raw = data.get("revision")
        revision = parse_datetime(raw) if isinstance(raw, str) and len(raw) <= 64 else None
        if revision != source.updated_at:
            return "pending", None
        if source.is_active and data["published"]:
            return "active", data["has_history"]
        if not source.is_active and data["paused"]:
            return "paused", data["has_history"]
        return "pending", None
    except (go_history.GoHistoryUnavailable, TypeError, ValueError, OverflowError):
        return "unavailable", None


def _snapshot(project, source):
    state, _ = _observe(project, source)
    return {
        "id": str(source.pk), "is_active": source.is_active, "state": state,
        "revision": source.updated_at.isoformat(),
    }


def _validate_resume(project, source):
    from apps.ingress.versioned_admission import require_versioned_source_shape

    require_versioned_source_shape(
        project,source.provider,source.go_managed,source.routing,source.reference_path,
    )
    try:
        secret = source.get_signing_secret()
    except (ImproperlyConfigured, ValueError):
        raise ValidationError({"is_active": "Configure a valid signing secret first."}) from None
    if not secret or (source.provider == "stripe" and not secret.startswith("whsec_")):
        raise ValidationError({"is_active": "Configure the provider signing secret first."})
    if source.uses_go and (len(secret) < 16 or not shopify_setup_available(project)):
        raise ValidationError({"is_active": "Managed ingress is not ready for this project."})
    if source.uses_go and source.provider in NATIVE_SETUP_PROVIDERS:
        _require_native_credential(
            project, source.provider, secret, origin=shopify_ingest_origin(project),
        )
    if source.uses_go and source.provider != IncomingSource.Provider.CUSTOM:
        # Evaluate exactly the proposed active state without mutating the locked
        # persisted source. Typed conditions may no longer be publishable.
        candidate = copy(source)
        candidate.is_active = True
        routes = managed_route_rows(project.pk, [source])
        if (
            candidate.routing != IncomingSource.Routing.RULES or candidate.reference_path
            or not any(
                managed_route_payload(candidate, *fields) is not None
                for fields in routes.values_list(*MANAGED_ROUTE_FIELDS).iterator()
            )
        ):
            raise ValidationError({"is_active": "Configure an active destination first."})


def _locked_source(project, source_id):
    # Match intake/capacity lock ordering, even on plans with no source cap.
    get_object_or_404(
        Account.objects.select_for_update(no_key=True), pk=project.account_id, is_active=True,
    )
    current = get_object_or_404(
        Project.objects.select_for_update(no_key=True),
        pk=project.pk, account_id=project.account_id, is_active=True,
        environment=project.environment,
    )
    source = get_object_or_404(
        IncomingSource.objects.select_for_update(), pk=source_id, project=current,
    )
    return current, source


def _authorize_locked(request, project):
    from apps.api_keys.project_access import is_resource_request, reauthorize_resource_key

    if is_resource_request(request):
        reauthorize_resource_key(request, project.pk)
        return
    # Account, project and source are already locked. Serialize user and token
    # changes in the same order as session revocation; lock membership too.
    user = get_user_model().objects.select_for_update(no_key=True).filter(
        pk=request.user.pk, is_active=True,
    ).first()
    if user is None:
        raise AuthenticationFailed("Invalid or expired control-plane token.")
    token = ControlToken.objects.select_for_update(no_key=True).filter(
        pk=getattr(request.auth, "pk", None), user=user,
    ).first()
    if token is None:
        raise AuthenticationFailed("Invalid or expired control-plane token.")
    member = get_object_or_404(
        AccountMembership.objects.select_for_update(no_key=True),
        account_id=project.account_id, user=user, is_active=True,
    )
    require_role(member, AccountMembership.Role.DEVELOPER)
    # Re-authenticate only after all row locks have been acquired. This checks
    # current expiry, revocation, account identity, and the normal MFA policy.
    _reauthenticate(request, token.pk)


def _reauthenticate(request, token_id):
    from apps.api_keys.project_access import is_resource_request, reauthorize_resource_key

    if is_resource_request(request):
        if request.auth.pk != token_id:
            raise AuthenticationFailed("Invalid or expired project API key.")
        reauthorize_resource_key(request, request.auth.project_id)
        return
    result = ControlPlaneTokenAuthentication().authenticate(request)
    if result is None or result[1].pk != token_id:
        raise AuthenticationFailed("Invalid or expired control-plane token.")


class IncomingSourceLifecycleView(ControlPlaneAuthenticatedView):
    @extend_schema(responses={200: dict})
    def get(self, request, project_id, source_id):
        project = _project(request, project_id)
        source = get_object_or_404(IncomingSource, pk=source_id, project=project)
        return Response(_snapshot(project, source), headers={"Cache-Control": "private, no-store"})

    @extend_schema(request=SourceStateInput, responses={200: dict, 202: dict})
    def patch(self, request, project_id, source_id):
        project = _project(request, project_id, write=True)
        form = SourceStateInput(data=request.data)
        form.is_valid(raise_exception=True)
        desired = form.validated_data["is_active"]
        with transaction.atomic():
            project, source = _locked_source(project, source_id)
            _authorize_locked(request, project)
            if source.is_active != desired:
                if desired:
                    _validate_resume(project, source)
                    require_ingress_slot(project, "source")
                # Managed-resume readiness may involve a network probe.
                _reauthenticate(request, request.auth.pk)
                source.is_active = desired
                source.save(update_fields=["is_active", "updated_at"])
        snapshot = _snapshot(project, source)
        acknowledged = snapshot["state"] == ("active" if desired else "paused")
        return Response(
            snapshot, status=status.HTTP_200_OK if acknowledged else status.HTTP_202_ACCEPTED,
            headers={"Cache-Control": "private, no-store"},
        )

    @extend_schema(responses={204: None, 409: dict})
    def delete(self, request, project_id, source_id):
        project = _project(request, project_id, write=True)
        source = get_object_or_404(IncomingSource, pk=source_id, project=project)
        if source.is_active:
            return Response({"detail": "Pause this source before deleting it."}, status=409)
        observed, has_history = _observe(project, source)
        if observed != "paused" or (source.uses_go and has_history is not False):
            return Response(
                {"detail": "Wait for the pause or preserve the source's retained Go history."},
                status=409,
            )
        revision = source.updated_at
        with transaction.atomic():
            project, source = _locked_source(project, source_id)
            _authorize_locked(request, project)
            if source.is_active or source.updated_at != revision:
                return Response({"detail": "Source state changed. Try again."}, status=409)
            # History and outstanding reference credentials are never cascaded.
            # Ordinary event rules are source configuration and may be removed.
            if (
                source.messages.exists() or source.receipts.exists()
                or source.bindings.exists() or source.registration_keys.exists()
            ):
                return Response(
                    {"detail": "This source has retained history or reference configuration."},
                    status=409,
                )
            _reauthenticate(request, request.auth.pk)
            try:
                with transaction.atomic():
                    source.delete()
            except ProtectedError:
                return Response({"detail": "This source has retained dependencies."}, status=409)
        return Response(status=status.HTTP_204_NO_CONTENT)
