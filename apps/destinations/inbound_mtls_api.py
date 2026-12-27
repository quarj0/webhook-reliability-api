"""Prepare scoped inbound mTLS credentials; no public listener activation."""

import hashlib
import secrets
from datetime import timedelta

from cryptography import x509
from cryptography.exceptions import UnsupportedAlgorithm
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec, ed25519, rsa
from cryptography.x509.oid import ExtendedKeyUsageOID
from django.contrib.auth import get_user_model
from django.db import DatabaseError, transaction
from django.shortcuts import get_object_or_404
from django.utils import timezone
from django.views.decorators.debug import sensitive_variables
from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.exceptions import AuthenticationFailed, PermissionDenied, ValidationError
from rest_framework.parsers import JSONParser
from rest_framework.response import Response

from apps.controlplane.authentication import ControlPlaneTokenAuthentication
from apps.controlplane.base import ControlPlaneAuthenticatedView
from apps.controlplane.models import WorkspaceAuditEvent
from apps.destinations.inbound_mtls_issuer import (
    CSR_LIMIT,
    MAX_CERT_DAYS,
    issue_client_certificate,
    parse_csr,
)
from apps.destinations.inbound_mtls_readiness import (
    read_mtls_readiness,
    readiness_scope,
)
from apps.destinations.inbound_mtls_readiness import (
    unavailable as readiness_unavailable,
)
from apps.destinations.models import InboundMTLSCredential
from apps.destinations.mtls_api import mtls_project_scope
from apps.destinations.mtls_credentials import CERTIFICATE_LIMIT, _certificates, _extension
from apps.destinations.mtls_entitlement import (
    authority_filter,
    binding_fields,
    mtls_authorities,
    mtls_contract,
)

MAX_ACTIVE = 10
PRIVATE = {"Cache-Control": "private, no-store"}


def _client_certificate(value):
    try:
        chain = _certificates(value.encode("ascii"))
        if len(chain) != 1:
            raise ValueError
        cert = chain[0]
        now = timezone.now()
        basic = _extension(cert, x509.BasicConstraints)
        usage = _extension(cert, x509.KeyUsage)
        eku = _extension(cert, x509.ExtendedKeyUsage)
        key = cert.public_key()
        if (
            not cert.not_valid_before_utc <= now < cert.not_valid_after_utc
            or (basic is not None and basic.ca)
            or (usage is not None and not usage.digital_signature)
            or eku is None
            or ExtendedKeyUsageOID.CLIENT_AUTH not in eku
            or not (
                isinstance(key, rsa.RSAPublicKey)
                and key.key_size >= 2048
                or isinstance(key, ec.EllipticCurvePublicKey)
                and isinstance(key.curve, (ec.SECP256R1, ec.SECP384R1, ec.SECP521R1))
                or isinstance(key, ed25519.Ed25519PublicKey)
            )
        ):
            raise ValueError
        return cert.fingerprint(hashes.SHA256()).hex(), cert.not_valid_after_utc
    except ValueError, TypeError, UnicodeError, UnsupportedAlgorithm, x509.DuplicateExtension:
        raise ValidationError(
            "Provide a valid PEM client-authentication leaf certificate."
        ) from None


class InboundMTLSInput(serializers.Serializer):
    name = serializers.CharField(max_length=100)
    certificate_pem = serializers.CharField(
        max_length=CERTIFICATE_LIMIT, write_only=True, required=False,
    )
    csr_pem = serializers.CharField(max_length=CSR_LIMIT, write_only=True, required=False)
    expires_days = serializers.IntegerField(min_value=1, max_value=365)

    def to_internal_value(self, data):
        common = {"name", "expires_days"}
        if not isinstance(data, dict) or set(data) not in (
            common | {"certificate_pem"}, common | {"csr_pem"},
        ):
            raise ValidationError(
                {"non_field_errors": [
                    "Submit name, expiry and exactly one public certificate or CSR."
                ]}
            )
        return super().to_internal_value(data)

    def validate_certificate_pem(self, value):
        return _client_certificate(value)

    def validate_csr_pem(self, value):
        return parse_csr(value)

    def validate(self, attrs):
        if "csr_pem" in attrs and attrs["expires_days"] > MAX_CERT_DAYS:
            raise ValidationError("Managed client certificates expire within 30 days.")
        return attrs


class InboundMTLSMetadata(serializers.Serializer):
    id = serializers.UUIDField()
    name = serializers.CharField()
    masked_key = serializers.CharField()
    certificate_fingerprint = serializers.CharField()
    certificate_expires_at = serializers.DateTimeField()
    expires_at = serializers.DateTimeField()
    revoked_at = serializers.DateTimeField(allow_null=True)
    created_at = serializers.DateTimeField()


class InboundMTLSStatus(serializers.Serializer):
    project_id = serializers.UUIDField()
    environment = serializers.CharField()
    entitled = serializers.BooleanField()
    runtime_available = serializers.BooleanField()
    credentials = InboundMTLSMetadata(many=True)


class InboundMTLSIssueResult(serializers.Serializer):
    credential = InboundMTLSMetadata()
    token = serializers.CharField()
    certificate_pem = serializers.CharField(required=False)
    runtime_available = serializers.BooleanField()


def _credential_rows(project, *, lock=False):
    rows = InboundMTLSCredential.objects.filter(
        account_id=project.account_id,
        project_id=project.pk,
        environment=project.environment,
    )
    return rows.select_for_update() if lock else rows


def _recheck_managed_scope(request, project):
    # A command can take several seconds. Recheck the original token and
    # fresh local MFA/SAML, project and membership under their existing locks.
    # A concurrent account deactivator holding the user row cannot be allowed
    # to block while waiting for the already locked workspace.
    fresh = mtls_project_scope(request, project.pk, write=True)
    try:
        with transaction.atomic():
            active_user = get_user_model().objects.select_for_update(nowait=True).filter(
                pk=request.user.pk, is_active=True,
            ).exists()
    except DatabaseError:
        raise PermissionDenied("The authenticated session is unavailable.") from None
    if not active_user or fresh.account_id != project.account_id:
        raise PermissionDenied("The authenticated session is unavailable.")
    return fresh


class InboundMTLSCredentialsView(ControlPlaneAuthenticatedView):
    parser_classes = [JSONParser]

    @extend_schema(responses=InboundMTLSStatus)
    def get(self, request, project_id):
        project = mtls_project_scope(request, project_id, write=False)
        rows = _credential_rows(project).order_by("-created_at")[:100]
        return Response(
            {
                "project_id": project.pk,
                "environment": project.environment,
                "entitled": mtls_contract(project) is not None,
                "runtime_available": False,
                "credentials": InboundMTLSMetadata(rows, many=True).data,
            },
            headers=PRIVATE,
        )

    @extend_schema(request=InboundMTLSInput, responses={201: InboundMTLSIssueResult})
    @transaction.atomic
    @sensitive_variables("raw", "internal")
    def post(self, request, project_id):
        project = mtls_project_scope(request, project_id, write=True)
        authorities = mtls_authorities(project)
        grant = mtls_contract(project, authorities=authorities)
        if grant is None:
            raise PermissionDenied(
                "mTLS requires an active paid workspace plan or approved Custom agreement."
            )
        data = InboundMTLSInput(data=request.data)
        data.is_valid(raise_exception=True)
        now = timezone.now()
        if (
            _credential_rows(project, lock=True)
            .filter(
                authority_filter(authorities),
                revoked_at__isnull=True,
                expires_at__gt=now,
            )
            .count()
            >= MAX_ACTIVE
        ):
            raise ValidationError("Revoke an existing inbound client credential first.")
        issued_pem = None
        audit = {}
        if "csr_pem" in data.validated_data:
            issued_pem, fingerprint, cert_expiry, serial = issue_client_certificate(
                project, grant, data.validated_data["csr_pem"],
                days=data.validated_data["expires_days"],
            )
            # Never publish a grant whose commercial authority changed while
            # the isolated issuer was preparing the public certificate.
            project = _recheck_managed_scope(request, project)
            fresh = mtls_contract(project)
            if (
                fresh is None
                or binding_fields(fresh) != binding_fields(grant)
                or cert_expiry > fresh.valid_until
            ):
                raise PermissionDenied("The paid workspace authority has changed.")
            grant = fresh
            audit = {"issuer_serial": serial}
        else:
            fingerprint, cert_expiry = data.validated_data["certificate_pem"]
        expires = min(
            now + timedelta(days=data.validated_data["expires_days"]),
            cert_expiry,
            grant.valid_until,
        )
        if expires <= timezone.now():
            raise ValidationError("The certificate or contract expires too soon.")
        raw = "whmtls_" + secrets.token_hex(32)
        internal = secrets.token_hex(32)
        credential = InboundMTLSCredential.objects.create(
            project=project,
            account_id=project.account_id,
            environment=project.environment,
            name=data.validated_data["name"],
            **binding_fields(grant),
            external_digest=hashlib.sha256(raw.encode()).hexdigest(),
            internal_digest=internal,
            masked_key=raw[:15] + "…" + raw[-4:],
            certificate_fingerprint=fingerprint,
            certificate_expires_at=cert_expiry,
            expires_at=expires,
        )
        WorkspaceAuditEvent.objects.create(
            account_id=project.account_id,
            actor=request.user,
            action="mtls.inbound.prepared",
            subject=str(credential.pk),
            metadata={"generation": str(credential.generation), **audit},
        )
        return Response(
            {
                "credential": InboundMTLSMetadata(credential).data,
                "token": raw,
                **({"certificate_pem": issued_pem} if issued_pem is not None else {}),
                "runtime_available": False,
            },
            status=201,
            headers=PRIVATE,
        )


class InboundMTLSCredentialRevokeView(ControlPlaneAuthenticatedView):
    @extend_schema(request=None, responses={200: InboundMTLSMetadata})
    @transaction.atomic
    def delete(self, request, project_id, credential_id):
        project = mtls_project_scope(request, project_id, write=True)
        credential = get_object_or_404(_credential_rows(project, lock=True), pk=credential_id)
        if credential.revoked_at is None:
            credential.revoked_at = timezone.now()
            credential.save(update_fields=["revoked_at"])
            WorkspaceAuditEvent.objects.create(
                account_id=project.account_id,
                actor=request.user,
                action="mtls.inbound.revoked",
                subject=str(credential.pk),
                metadata={"generation": str(credential.generation)},
            )
        return Response(InboundMTLSMetadata(credential).data, headers=PRIVATE)


class InboundMTLSReadinessView(ControlPlaneAuthenticatedView):
    """Additive scoped observation; the legacy preparation API stays unchanged."""

    @extend_schema(responses={200: dict})
    def get(self, request, project_id):
        project = mtls_project_scope(request, project_id, write=False)
        result, snapshot = read_mtls_readiness(project)
        # The original bearer, SAML scope and project role may have changed
        # during the bounded network read. No stale positive result is exposed.
        fresh = ControlPlaneTokenAuthentication().authenticate(request, touch_last_used=False)
        if fresh is None or fresh[0].pk != request.user.pk or fresh[1].pk != request.auth.pk:
            raise AuthenticationFailed("The authenticated session is unavailable.")
        current = mtls_project_scope(request, project_id, write=False)
        if snapshot is None or current.account_id != project.account_id or (
            readiness_scope(current) != snapshot
        ):
            result = readiness_unavailable()
        return Response(result, headers=PRIVATE)
