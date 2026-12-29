"""Private, revision-fenced Studio preferences. No delivery or quota mutation."""

import base64
import binascii
import json
import os
import re
from functools import wraps
from uuid import uuid4

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import DatabaseError, transaction
from django.shortcuts import get_object_or_404
from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.exceptions import AuthenticationFailed, ParseError, PermissionDenied
from rest_framework.parsers import JSONParser
from rest_framework.response import Response
from rest_framework.throttling import UserRateThrottle

from apps.controlplane.access import get_project_membership, require_role
from apps.controlplane.authentication import ControlPlaneTokenAuthentication
from apps.controlplane.base import ControlPlaneAuthenticatedView
from apps.controlplane.models import AccountMembership, ControlToken, UserPublicIdentity
from apps.webhooks.log_redaction import HOOKSTRIDE_CREDENTIAL_PATTERN
from apps.webhooks.models import Account, Endpoint, Project

from .models import StudioDraft

_FIELDS = {"destination", "event_type", "payload_json", "revision"}
_HEADERS = {"Cache-Control": "private, no-store"}
_PURPOSE = b"hookstride:dashboard-studio-draft:aes-gcm:v1"
_MAX_BODY = 6 * 256 * 1024 + 1024


class BoundedDraftParser(JSONParser):
    def parse(self, stream, media_type=None, parser_context=None):
        try:
            raw = stream.read(_MAX_BODY + 1)
            if len(raw) > _MAX_BODY:
                raise ValueError
            def strict_fields(pairs):
                result = {}
                for key, value in pairs:
                    if key in result:
                        raise ValueError
                    result[key] = value
                return result
            return json.loads(raw.decode("utf-8"), object_pairs_hook=strict_fields)
        except (ValueError, UnicodeError, RecursionError):
            raise ParseError("Enter a valid Studio configuration.") from None


class StudioTextField(serializers.CharField):
    def to_internal_value(self, data):
        if not isinstance(data, str):
            self.fail("invalid")
        return super().to_internal_value(data)


def _invalid_json_constant(_):
    raise ValueError("JSON constants are not supported")


class StudioDraftInput(serializers.Serializer):
    revision = serializers.UUIDField(allow_null=True)
    destination = serializers.UUIDField()
    event_type = StudioTextField(trim_whitespace=False, max_length=160)
    payload_json = StudioTextField(trim_whitespace=False, max_length=256 * 1024)

    def validate(self, attrs):
        # Saved preferences are not a delivery request. Preserve the exact
        # approved dispatch grammar/UTF-8 byte cap and original JSON bytes.
        event_type, payload = attrs["event_type"], attrs["payload_json"]
        if not event_type.strip() or not re.fullmatch(r"[ -~]{1,160}", event_type):
            raise serializers.ValidationError({
                "event_type": "Enter 1–160 printable ASCII characters.",
            })
        try:
            if len(payload.encode("utf-8")) > 256 * 1024:
                raise ValueError
            json.loads(
                payload, parse_int=str, parse_float=str, parse_constant=_invalid_json_constant,
            )
        except (ValueError, UnicodeError, RecursionError):
            raise serializers.ValidationError({
                "payload_json": "Enter valid JSON up to 256 KiB.",
            }) from None
        return attrs

class StudioDraftThrottle(UserRateThrottle):
    # A separate bucket: editing a draft cannot consume live test quota.
    scope = "studio_draft"
    rate = "60/min"


def reject_draft_credentials(draft):
    """Do not persist recognized platform credentials, even in escaped JSON.

    The delivery input is not changed. Preserve duplicate keys when checking
    so a credential in a superseded key cannot be missed by JSON parsing.
    """
    event_type, payload = draft["event_type"], draft["payload_json"]
    if HOOKSTRIDE_CREDENTIAL_PATTERN.search(event_type) or HOOKSTRIDE_CREDENTIAL_PATTERN.search(
        payload
    ):
        return Response({
            "code": "STUDIO_CREDENTIAL_NOT_SAVED",
            "detail": "Remove Hookstride credentials from the configuration before saving.",
        }, status=400)
    try:
        decoded = json.loads(payload, object_pairs_hook=list, parse_int=str, parse_float=str)
    except (ValueError, RecursionError):
        return Response({"detail": "Enter a valid Studio configuration."}, status=400)
    pending = [decoded]
    while pending:
        value = pending.pop()
        if isinstance(value, str):
            if HOOKSTRIDE_CREDENTIAL_PATTERN.search(value):
                return Response({
                    "code": "STUDIO_CREDENTIAL_NOT_SAVED",
                    "detail": "Remove Hookstride credentials from the configuration before saving.",
                }, status=400)
        elif isinstance(value, (tuple, list)):
            pending.extend(value)
    return None


def _key(root):
    if len(root) < 50:
        raise ValueError("Studio draft encryption unavailable")
    return HKDF(algorithm=hashes.SHA256(), length=32, salt=None, info=_PURPOSE).derive(
        root.encode()
    )


def _aad(member, project, revision, environment=None):
    # A copied row/ciphertext is not decryptable in a different actor,
    # membership, workspace, project, environment or revision.
    return json.dumps([
        _PURPOSE.decode(), str(member.user_id), str(member.pk),
        str(project.account_id), str(project.pk), environment or project.environment, str(revision),
    ], separators=(",", ":")).encode("ascii")


def _encrypt(member, project, revision, value, *, environment=None):
    nonce = os.urandom(12)
    body = json.dumps(value, ensure_ascii=True, separators=(",", ":")).encode("ascii")
    sealed = AESGCM(_key(settings.SECRET_KEY)).encrypt(
        nonce, body, _aad(member, project, revision, environment),
    )
    return "v1:" + base64.urlsafe_b64encode(nonce + sealed).decode("ascii")


def _decrypt(member, project, row, *, environment=None, fields=None):
    if not row.ciphertext.startswith("v1:"):
        raise ValueError("Unsupported Studio draft format")
    raw = base64.b64decode(row.ciphertext[3:].encode("ascii"), altchars=b"-_", validate=True)
    if len(raw) < 29 or len(raw) > _MAX_BODY + 64:
        raise ValueError("Invalid Studio draft")
    for key in [settings.SECRET_KEY, *settings.SECRET_KEY_FALLBACKS]:
        try:
            plain = AESGCM(_key(key)).decrypt(
                raw[:12], raw[12:], _aad(member, project, row.revision, environment),
            )
            value = json.loads(plain)
            expected = fields if fields is not None else _FIELDS - {"revision"}
            if not isinstance(value, dict) or set(value) != expected:
                raise ValueError("Invalid Studio draft")
            return value
        except InvalidTag:
            continue
    raise ValueError("Studio draft unavailable")


def draft_transaction(view):
    """Only retry contention after the entire preference transaction rolls back."""
    @wraps(view)
    def wrapped(*args, **kwargs):
        try:
            with transaction.atomic():
                return view(*args, **kwargs)
        except DatabaseError as exc:
            if getattr(exc.__cause__, "sqlstate", None) not in {"55P03", "40P01"}:
                raise
            return Response({"code": "STUDIO_DRAFT_BUSY",
                             "detail": "Studio configuration is temporarily busy."}, status=503)
    return wrapped


def _locked_scope(request, project_id):
    token = request.auth
    if not isinstance(token, ControlToken) or token.name != "Dashboard session" or token.purpose:
        raise PermissionDenied("Sign in to the dashboard to use a saved Studio draft.")
    project, member = get_project_membership(request.user, project_id)
    require_role(member, AccountMembership.Role.DEVELOPER)
    get_object_or_404(get_user_model().objects.select_for_update(nowait=True),
                      pk=request.user.pk, is_active=True)
    get_object_or_404(Account.objects.select_for_update(no_key=True, nowait=True),
                      pk=project.account_id, is_active=True)
    project = get_object_or_404(
        Project.objects.select_for_update(nowait=True),
        pk=project_id, account_id=project.account_id, is_active=True,
        environment=Project.Environment.PRODUCTION,
    )
    member = get_object_or_404(
        AccountMembership.objects.select_for_update(nowait=True),
        pk=member.pk, user_id=request.user.pk, account_id=project.account_id, is_active=True,
    )
    require_role(member, AccountMembership.Role.DEVELOPER)
    token = (
        ControlToken.objects.select_for_update(nowait=True, of=("self",))
        .select_related("user").filter(
            pk=token.pk, user_id=member.user_id, name="Dashboard session", purpose="",
        ).first()
    )
    if token is None or not token.is_usable():
        raise AuthenticationFailed("Invalid or revoked dashboard session.")
    if token.login_method == ControlToken.LoginMethod.SAML:
        raise AuthenticationFailed("Invalid or revoked dashboard session.")
    verified = ControlPlaneTokenAuthentication().authenticate(request)
    if verified is None or (verified[0].pk, verified[1].pk) != (member.user_id, token.pk):
        raise AuthenticationFailed("Invalid or revoked dashboard session.")
    actor = UserPublicIdentity.objects.filter(user_id=member.user_id).values_list(
        "public_id", flat=True,
    ).first()
    if (
        actor is None or request.headers.get("X-Hookstride-Studio-Actor") != str(actor)
        or request.headers.get("X-Hookstride-Studio-Workspace") != str(project.account_id)
        or request.headers.get("X-Hookstride-Project-Environment") != "v1:production"
    ):
        raise PermissionDenied("This Studio configuration belongs to another dashboard scope.")
    return project, member, str(actor)


class StudioDraftView(ControlPlaneAuthenticatedView):
    throttle_classes = (StudioDraftThrottle,)
    parser_classes = (BoundedDraftParser,)

    def finalize_response(self, request, response, *args, **kwargs):
        response = super().finalize_response(request, response, *args, **kwargs)
        response["Cache-Control"] = _HEADERS["Cache-Control"]
        return response

    @extend_schema(responses={200: dict, 403: dict, 404: dict, 503: dict})
    @draft_transaction
    def get(self, request, project_id):
        project, member, actor = _locked_scope(request, project_id)
        if request.query_params or "X-Hookstride-Delivery-Key" in request.headers:
            return Response({"detail": "Use your dashboard session."}, status=400)
        row = StudioDraft.objects.filter(membership=member, project=project).first()
        draft = None
        if row:
            try:
                draft = _decrypt(member, project, row)
            except (ValueError, TypeError, UnicodeError, binascii.Error, RecursionError):
                return Response(
                    {"detail": "Saved Studio configuration is unavailable."}, status=503,
                )
        return Response({
            "project": str(project.pk), "workspace": str(project.account_id), "actor": actor,
            "environment": project.environment, "revision": str(row.revision) if row else None,
            "draft": draft,
        })

    @extend_schema(request=StudioDraftInput, responses={
        200: dict, 400: dict, 403: dict, 404: dict, 409: dict, 429: dict, 503: dict,
    })
    @draft_transaction
    def put(self, request, project_id):
        project, member, actor = _locked_scope(request, project_id)
        if (
            request.query_params or "X-Hookstride-Delivery-Key" in request.headers
            or not isinstance(request.data, dict) or set(request.data) != _FIELDS
        ):
            return Response({"detail": "Enter a valid Studio configuration."}, status=400)
        data = StudioDraftInput(data=request.data)
        data.is_valid(raise_exception=True)
        value = data.validated_data
        rejection = reject_draft_credentials(value)
        if rejection is not None:
            return rejection
        expected = value.pop("revision")
        destination = get_object_or_404(
            Endpoint.objects.select_for_update(nowait=True), pk=value["destination"],
            project=project, is_active=True, transport=Endpoint.Transport.HTTP,
        )
        row = StudioDraft.objects.select_for_update(nowait=True).filter(
            membership=member, project=project,
        ).first()
        if expected != (row.revision if row else None):
            return Response({
                "detail": "Studio configuration changed elsewhere. Reload before saving again."
            }, status=409)
        value["destination"] = str(destination.pk)
        revision = uuid4()
        try:
            ciphertext = _encrypt(member, project, revision, value)
        except (ValueError, TypeError, UnicodeError):
            return Response({"detail": "Studio configuration could not be saved."}, status=503)
        if row:
            row.revision, row.ciphertext = revision, ciphertext
            row.save(update_fields=["revision", "ciphertext"])
        else:
            StudioDraft.objects.create(
                membership=member, project=project, revision=revision, ciphertext=ciphertext,
            )
        return Response({
            "project": str(project.pk), "workspace": str(project.account_id), "actor": actor,
            "environment": project.environment, "revision": str(revision),
        })
