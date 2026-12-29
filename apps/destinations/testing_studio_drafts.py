"""Durable Testing Studio configuration, entirely separate from live delivery."""

import binascii
import json
from uuid import uuid4

from django.shortcuts import get_object_or_404
from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.exceptions import AuthenticationFailed, PermissionDenied
from rest_framework.response import Response

from apps.controlplane.authentication import ControlPlaneTokenAuthentication
from apps.controlplane.models import AccountMembership, ControlToken, UserPublicIdentity
from apps.ingress.models import TestingWorkspaceDestination, TestingWorkspaceSource
from apps.ingress.testing_workspace_api import (
    SIMULATORS,
    TestingWorkspaceView,
    _project,
    _workspace,
)
from apps.ingress.testing_workspace_events import MAX_INPUT_BYTES, RunSimulationInput

from .go_test import StudioTextField
from .models import TestingStudioDraft
from .studio_drafts import (
    BoundedDraftParser,
    StudioDraftThrottle,
    _decrypt,
    _encrypt,
    draft_transaction,
    reject_draft_credentials,
)

_FIELDS = {"mode", "target", "event_type", "payload_json", "http_status", "revision"}
_MODELS = {"source": TestingWorkspaceSource, "destination": TestingWorkspaceDestination}


class TestingDraftInput(serializers.Serializer):
    revision = serializers.UUIDField(allow_null=True)
    mode = serializers.ChoiceField(choices=tuple(_MODELS))
    target = serializers.UUIDField()
    event_type = StudioTextField(max_length=160, trim_whitespace=False)
    payload_json = StudioTextField(max_length=MAX_INPUT_BYTES, trim_whitespace=False)
    http_status = serializers.ChoiceField(choices=(200, 202, 400, 401, 429, 500, 503))

    def validate(self, attrs):
        try:
            raw = attrs["payload_json"]
            if len(raw.encode("utf-8")) > MAX_INPUT_BYTES:
                raise ValueError
            payload = json.loads(raw)
            if not isinstance(payload, dict) or type(self.initial_data["http_status"]) is not int:
                raise ValueError
        except (ValueError, RecursionError, UnicodeError):
            raise serializers.ValidationError("Enter a valid JSON object up to 32 KiB.") from None
        validated = RunSimulationInput(data={
            "request_id": uuid4(), attrs["mode"] + "_id": attrs["target"],
            "event_type": attrs["event_type"], "payload": payload,
            "http_status": attrs["http_status"],
        })
        try:
            validated.is_valid(raise_exception=True)
        except RecursionError:
            raise serializers.ValidationError("Testing JSON is too deeply nested.") from None
        return attrs


def _locked_scope(request, workspace_id, project_id):
    token = request.auth
    if not isinstance(token, ControlToken) or token.name != "Dashboard session" or token.purpose:
        raise PermissionDenied("Sign in to the dashboard to use your Testing draft.")
    workspace, _ = _workspace(request, workspace_id, SIMULATORS, nowait=True)
    project = _project(workspace, project_id, nowait=True)
    membership = get_object_or_404(
        AccountMembership.objects.select_for_update(nowait=True),
        account=workspace, user_id=request.user.pk, is_active=True,
    )
    fresh = ControlPlaneTokenAuthentication().authenticate(request, touch_last_used=False)
    if (
        fresh is None or fresh[0].pk != membership.user_id or fresh[1].pk != token.pk
        or fresh[1].name != "Dashboard session" or fresh[1].purpose
    ):
        raise AuthenticationFailed("Invalid or revoked dashboard session.")
    actor = UserPublicIdentity.objects.filter(user_id=membership.user_id).values_list(
        "public_id", flat=True,
    ).first()
    if (
        actor is None or request.headers.get("X-Hookstride-Studio-Actor") != str(actor)
        or request.headers.get("X-Hookstride-Studio-Workspace") != str(workspace.pk)
        or request.headers.get("X-Hookstride-Project-Environment") != "v1:testing"
    ):
        raise PermissionDenied("This Testing draft belongs to another dashboard scope.")
    receipt = {
        "project": str(project.pk), "workspace": str(workspace.pk),
        "environment": "testing", "actor": str(actor),
    }
    return project, membership, receipt


class TestingStudioDraftView(TestingWorkspaceView):
    parser_classes = [BoundedDraftParser]
    throttle_classes = [StudioDraftThrottle]

    @extend_schema(responses={200: dict, 403: dict, 404: dict, 503: dict})
    @draft_transaction
    def get(self, request, workspace_id, project_id):
        project, membership, receipt = _locked_scope(request, workspace_id, project_id)
        if request.query_params or "X-Hookstride-Delivery-Key" in request.headers:
            return Response({"detail": "Use your dashboard session."}, status=400)
        row = TestingStudioDraft.objects.filter(membership=membership, project=project).first()
        draft = None
        if row:
            try:
                draft = _decrypt(
                    membership, project, row, environment="testing", fields=_FIELDS - {"revision"},
                )
            except (ValueError, TypeError, UnicodeError, binascii.Error, RecursionError):
                return Response(
                    {"detail": "Saved Testing configuration is unavailable."}, status=503,
                )
        return Response({
            **receipt, "revision": str(row.revision) if row else None, "draft": draft,
        })

    @extend_schema(request=TestingDraftInput, responses={
        200: dict, 400: dict, 403: dict, 404: dict, 409: dict, 429: dict, 503: dict,
    })
    @draft_transaction
    def put(self, request, workspace_id, project_id):
        project, membership, receipt = _locked_scope(request, workspace_id, project_id)
        if (
            request.query_params or "X-Hookstride-Delivery-Key" in request.headers
            or not isinstance(request.data, dict) or set(request.data) != _FIELDS
        ):
            return Response({"detail": "Enter a valid Testing configuration."}, status=400)
        form = TestingDraftInput(data=request.data)
        form.is_valid(raise_exception=True)
        draft = form.validated_data
        rejection = reject_draft_credentials(draft)
        if rejection is not None:
            return rejection
        expected = draft.pop("revision")
        target = get_object_or_404(
            _MODELS[draft["mode"]].objects.select_for_update(nowait=True),
            project=project, pk=draft["target"], is_active=True,
        )
        draft["target"] = str(target.pk)
        row = TestingStudioDraft.objects.select_for_update(nowait=True).filter(
            membership=membership, project=project,
        ).first()
        if expected != (row.revision if row else None):
            return Response({
                "detail": "Testing configuration changed elsewhere. Reload before saving again."
            }, status=409)
        revision = uuid4()
        try:
            ciphertext = _encrypt(membership, project, revision, draft, environment="testing")
        except (ValueError, TypeError, UnicodeError):
            return Response({"detail": "Testing configuration could not be saved."}, status=503)
        if row:
            row.revision, row.ciphertext = revision, ciphertext
            row.save(update_fields=["revision", "ciphertext"])
        else:
            TestingStudioDraft.objects.create(
                membership=membership, project=project, revision=revision, ciphertext=ciphertext,
            )
        return Response({**receipt, "revision": str(revision)})
