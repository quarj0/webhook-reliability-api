"""Owner-only SAML configuration; all trust is pinned without external metadata retrieval."""

import re
import uuid
from datetime import timedelta
from urllib.parse import urlsplit

from cryptography import x509
from cryptography.exceptions import UnsupportedAlgorithm
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, rsa
from django.contrib.auth import get_user_model
from django.db import transaction
from django.shortcuts import get_object_or_404
from django.utils import timezone
from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.exceptions import PermissionDenied
from rest_framework.response import Response

from apps.billing.workspace_entitlements import lock_workspace
from apps.controlplane.base import ControlPlaneAuthenticatedView
from apps.controlplane.models import (
    AccountMembership,
    ControlToken,
    UserMFA,
    WorkspaceAuditEvent,
)
from apps.security.models import WorkspaceSAMLConfiguration, WorkspaceSAMLDomain
from apps.security.passwordless import require_secure_transport
from apps.security.saml_entitlement import workspace_saml_authority

FRESHNESS = timedelta(minutes=20)
PEM_CERTIFICATE = re.compile(
    r"-----BEGIN CERTIFICATE-----\s+[A-Za-z0-9+/=\r\n]+\s+-----END CERTIFICATE-----"
)


def _parse_uri(value, *, redirect=False):
    if any(char.isspace() or ord(char) < 32 or ord(char) == 127 for char in value):
        raise serializers.ValidationError("Use an absolute URI without whitespace.")
    try:
        parsed = urlsplit(value)
        if redirect and (
            parsed.scheme != "https"
            or not parsed.hostname
            or parsed.username is not None
            or parsed.password is not None
            or parsed.port not in (None, 443)
            or parsed.fragment
            or parsed.query
            or "\\" in value
        ):
            raise ValueError
        if not redirect and (
            parsed.scheme not in ("http", "https", "urn")
            or (parsed.scheme != "urn" and not parsed.hostname)
            or (parsed.scheme == "urn" and not parsed.path)
        ):
            raise ValueError
    except ValueError as exc:
        raise serializers.ValidationError(
            "Use an absolute HTTPS SSO URL." if redirect else "Use an absolute IdP entity URI."
        ) from exc
    return value


def _signing_certificate(value):
    value = value.strip()
    if not PEM_CERTIFICATE.fullmatch(value):
        raise serializers.ValidationError(
            "Provide exactly one PEM-encoded public X.509 certificate."
        )
    try:
        cert = x509.load_pem_x509_certificate(value.encode("ascii"))
        key = cert.public_key()
        if not (
            isinstance(key, rsa.RSAPublicKey)
            and key.key_size >= 2048
            or isinstance(key, ec.EllipticCurvePublicKey)
            and key.key_size >= 256
        ):
            raise ValueError
        if not isinstance(
            cert.signature_hash_algorithm, (hashes.SHA256, hashes.SHA384, hashes.SHA512)
        ):
            raise ValueError
        now = timezone.now()
        if not cert.not_valid_before_utc <= now < cert.not_valid_after_utc:
            raise ValueError
        try:
            usage = cert.extensions.get_extension_for_class(x509.KeyUsage).value
        except x509.ExtensionNotFound:
            pass
        else:
            if not usage.digital_signature:
                raise ValueError
    except (ValueError, UnsupportedAlgorithm, UnicodeError, x509.DuplicateExtension) as exc:
        raise serializers.ValidationError(
            "Use a currently valid RSA-2048+ or EC-256+ certificate for digital signatures "
            "with a SHA-256 or stronger signature."
        ) from exc
    return cert


class WorkspaceSAMLInput(serializers.Serializer):
    idp_entity_id = serializers.CharField(max_length=1024, trim_whitespace=False)
    idp_sso_url = serializers.CharField(max_length=2048, trim_whitespace=False)
    idp_signing_certificate = serializers.CharField(max_length=16384, write_only=True)

    def to_internal_value(self, data):
        if not isinstance(data, dict) or set(data) != set(self.fields):
            raise serializers.ValidationError(
                {"non_field_errors": ["Submit only the three required IdP settings."]}
            )
        return super().to_internal_value(data)

    def validate_idp_entity_id(self, value):
        return _parse_uri(value)

    def validate_idp_sso_url(self, value):
        return _parse_uri(value, redirect=True)

    def validate_idp_signing_certificate(self, value):
        return _signing_certificate(value)


class WorkspaceSAMLSummary(serializers.Serializer):
    workspace_id = serializers.UUIDField()
    status = serializers.ChoiceField(choices=["unconfigured", "draft", "configured"])
    runtime_available = serializers.BooleanField()
    sp_metadata_url = serializers.CharField(allow_blank=True)
    sp_acs_url = serializers.CharField(allow_blank=True)
    sign_in_url = serializers.CharField(allow_blank=True)
    idp_entity_id = serializers.CharField()
    idp_sso_url = serializers.CharField()
    certificate_sha256 = serializers.CharField()
    certificate_expires_at = serializers.DateTimeField(allow_null=True)


@transaction.atomic
def _authorize(request, account_id, *, lock=False):
    require_secure_transport(request._request)
    memberships = AccountMembership.objects.filter(
        account_id=account_id,
        user_id=request.user.pk,
        is_active=True,
        account__is_active=True,
    )
    membership = get_object_or_404(memberships)
    if membership.role != AccountMembership.Role.OWNER:
        raise PermissionDenied("Only a workspace owner can manage its SAML configuration.")
    # Use the same user -> workspace -> membership -> token order as
    # workspace mutations and account provisioning. Never lock joined rows
    # implicitly: the session query formerly acquired the user last.
    if not get_user_model().objects.select_for_update().filter(
        pk=request.user.pk, is_active=True,
    ).exists():
        raise PermissionDenied("Sign in again with your authenticator to manage SAML settings.")
    lock_workspace(account_id, require_active=True)
    membership = get_object_or_404(memberships.select_for_update(of=("self",)))
    if membership.role != AccountMembership.Role.OWNER:
        raise PermissionDenied("Only a workspace owner can manage its SAML configuration.")
    session_query = ControlToken.objects.filter(
        pk=request.auth.pk,
        user_id=request.user.pk,
        name="Dashboard session",
        user__is_active=True,
        is_active=True,
        revoked_at__isnull=True,
        dashboard_without_mfa=False,
        expires_at__gt=timezone.now(),
        created_at__gt=timezone.now() - FRESHNESS,
        mfa_verified_at__gt=timezone.now() - FRESHNESS,
    )
    session_query = session_query.select_for_update(of=("self",))
    if not list(session_query[:1]):
        raise PermissionDenied("Sign in again with your authenticator to manage SAML settings.")
    mfa = UserMFA.objects.filter(user_id=request.user.pk, confirmed_at__isnull=False)
    mfa = mfa.select_for_update()
    if not list(mfa[:1]):
        raise PermissionDenied("An active authenticator is required to manage SAML settings.")
    configurations = WorkspaceSAMLConfiguration.objects.select_for_update().filter(
        account_id=membership.account_id,
    )
    result = configurations.first()
    authority = workspace_saml_authority(membership.account_id, config=result)
    if not authority:
        raise PermissionDenied({
            "detail": "SAML SSO requires an active Team plan or approved Custom agreement.",
            "code": "PLAN_FEATURE_REQUIRED",
            "feature": "saml_sso",
        })
    binding = authority.binding()
    if result is None:
        return WorkspaceSAMLConfiguration.objects.create(
            account_id=membership.account_id, **binding,
        )
    if any(getattr(result, field) != value for field, value in binding.items()):
        # Neither a superseded agreement nor an interrupted Team purchase
        # reactivates pinned trust. Only the freshly authenticated owner can
        # establish a new binding, reconfigure the IdP and map subjects.
        for field, value in binding.items():
            setattr(result, field, value)
        result.contract_expires_at = None
        result.revision = uuid.uuid4()
        result.idp_entity_id = result.idp_sso_url = result.idp_signing_certificate = ""
        result.certificate_sha256 = ""
        result.certificate_expires_at = None
        result.bindings.all().delete()
        WorkspaceSAMLDomain.objects.filter(configuration=result).delete()
        result.save()
    return result


def _summary(config):
    from rest_framework.exceptions import ValidationError

    from apps.security.saml_login import _valid_config, saml_origins, sp_values

    try:
        api, _ = saml_origins()
        metadata, acs = sp_values(config.account_id)
        login = api + f"/control/v2/auth/saml/{config.account_id}/start/"
    except ValidationError:
        metadata = acs = login = ""
    ready = bool(login and _valid_config(config, timezone.now()))
    return {
        "workspace_id": config.account_id,
        "status": "configured"
        if ready
        else "draft"
        if config.certificate_sha256
        else "unconfigured",
        "runtime_available": ready,
        "sp_metadata_url": metadata,
        "sp_acs_url": acs,
        "sign_in_url": login if ready else "",
        "idp_entity_id": config.idp_entity_id,
        "idp_sso_url": config.idp_sso_url,
        "certificate_sha256": config.certificate_sha256,
        "certificate_expires_at": config.certificate_expires_at,
    }


def _response(config):
    return Response(
        WorkspaceSAMLSummary(_summary(config)).data,
        headers={"Cache-Control": "private, no-store"},
    )


class WorkspaceSAMLConfigurationView(ControlPlaneAuthenticatedView):
    @extend_schema(responses=WorkspaceSAMLSummary)
    def get(self, request, account_id):
        return _response(_authorize(request, account_id))

    @extend_schema(request=WorkspaceSAMLInput, responses=WorkspaceSAMLSummary)
    @transaction.atomic
    def put(self, request, account_id):
        config = _authorize(request, account_id, lock=True)
        form = WorkspaceSAMLInput(data=request.data)
        form.is_valid(raise_exception=True)
        data = form.validated_data
        cert = data["idp_signing_certificate"]
        changed = (
            config.idp_entity_id != data["idp_entity_id"]
            or config.idp_sso_url != data["idp_sso_url"]
            or config.certificate_sha256 != cert.fingerprint(hashes.SHA256()).hex()
        )
        if not changed:
            return _response(config)
        config.idp_entity_id = data["idp_entity_id"]
        config.idp_sso_url = data["idp_sso_url"]
        config.idp_signing_certificate = cert.public_bytes(serialization.Encoding.PEM).decode(
            "ascii"
        )
        config.certificate_sha256 = cert.fingerprint(hashes.SHA256()).hex()
        config.certificate_expires_at = cert.not_valid_after_utc
        if changed:
            config.revision = uuid.uuid4()
            config.bindings.all().delete()
            WorkspaceSAMLDomain.objects.filter(configuration=config).delete()
        config.save(
            update_fields=[
                "idp_entity_id",
                "idp_sso_url",
                "idp_signing_certificate",
                "certificate_sha256",
                "certificate_expires_at",
                "updated_at",
                "revision",
            ]
        )
        WorkspaceAuditEvent.objects.create(
            account_id=config.account_id,
            actor=request.user,
            action="saml.configuration.updated",
            metadata={"certificate_sha256": config.certificate_sha256},
        )
        return _response(config)
