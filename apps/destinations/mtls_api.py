"""Admin-only preparation of scoped encrypted outbound TLS identities.

No endpoint switches to mTLS in this slice. The API makes that explicit;
credential preparation is not evidence of live authentication.
"""

import uuid
from datetime import timedelta

from django.core.exceptions import ImproperlyConfigured
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import DatabaseError, transaction
from django.shortcuts import get_object_or_404
from django.utils import timezone
from django.utils.decorators import method_decorator
from django.views.decorators.debug import sensitive_post_parameters, sensitive_variables
from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.exceptions import APIException, PermissionDenied
from rest_framework.parsers import JSONParser
from rest_framework.response import Response

from apps.billing.workspace_entitlements import lock_workspace
from apps.controlplane.access import get_project_membership, require_role
from apps.controlplane.base import ControlPlaneAuthenticatedView
from apps.controlplane.models import AccountMembership, ControlToken, UserMFA, WorkspaceAuditEvent
from apps.destinations.models import EndpointMTLSCredential
from apps.destinations.mtls_credentials import (
    CERTIFICATE_LIMIT,
    INVALID_CREDENTIAL,
    PRIVATE_KEY_LIMIT,
    encrypt_client_identity,
    receiver_url_digest,
    require_https_receiver,
    validate_client_identity,
)
from apps.destinations.mtls_entitlement import mtls_contract
from apps.destinations.mtls_readiness import authority_deadline
from apps.security.models import WorkspaceSAMLSession
from apps.security.passwordless import require_secure_transport
from apps.security.saml_identity import binding_is_current
from apps.webhooks.models import Endpoint, Project


class MTLSPreparationUnavailable(APIException):
    status_code = 503
    default_detail = "Client certificate preparation is temporarily unavailable."


class MTLSPreparationInput(serializers.Serializer):
    certificate_pem = serializers.CharField(
        max_length=CERTIFICATE_LIMIT,
        trim_whitespace=False,
        write_only=True,
    )
    private_key_pem = serializers.CharField(
        max_length=PRIVATE_KEY_LIMIT,
        trim_whitespace=False,
        write_only=True,
    )

    @sensitive_variables("attrs")
    def validate(self, attrs):
        if set(self.initial_data) != {"certificate_pem", "private_key_pem"}:
            raise serializers.ValidationError("Only certificate and private key are accepted.")
        try:
            self.metadata = validate_client_identity(**attrs, now=timezone.now())
        except ValueError:
            raise serializers.ValidationError(INVALID_CREDENTIAL) from None
        return attrs


def _lock_saml_write_scope(token, member, project):
    """Revalidate revocable SAML proof inside the credential mutation.

    The ordinary authentication step cannot protect against deletion of its
    binding before this workspace transaction. Lock the exact scoped proof
    and its trust rows; contention with a concurrent revoker denies the write
    rather than waiting with an inverted lock acquisition order.
    """
    if token.login_method != ControlToken.LoginMethod.SAML:
        return
    try:
        with transaction.atomic():
            proof = (
                WorkspaceSAMLSession.objects.select_related(
                    "binding__configuration__account",
                    "binding__membership__user",
                )
                .select_for_update(nowait=True)
                .filter(
                    token_id=token.pk,
                    binding__configuration__account_id=project.account_id,
                    binding__membership_id=member.pk,
                    binding__membership__user_id=token.user_id,
                )
                .first()
            )
    except DatabaseError:
        raise PermissionDenied("Workspace SAML session is unavailable.") from None
    if (
        proof is None
        or proof.configuration_revision != proof.binding.configuration.revision
        or not binding_is_current(proof.binding, timezone.now())
    ):
        raise PermissionDenied("Workspace SAML session is unavailable.")


def mtls_project_scope(request, project_id, *, write):
    require_secure_transport(request._request)
    project, member = get_project_membership(request.user, project_id)
    if project.environment != Project.Environment.PRODUCTION:
        raise PermissionDenied("Client certificate preparation requires a Production project.")
    require_role(member, AccountMembership.Role.ADMIN)
    if write:
        lock_workspace(project.account_id, require_active=True)
        project = get_object_or_404(
            Project.objects.select_for_update().filter(
                id=project.pk,
                account_id=project.account_id,
                environment=Project.Environment.PRODUCTION,
                is_active=True,
            ),
        )
        member = get_object_or_404(
            AccountMembership.objects.select_for_update().filter(
                account_id=project.account_id,
                user_id=request.user.pk,
                is_active=True,
            ),
        )
        require_role(member, AccountMembership.Role.ADMIN)
        now = timezone.now()
        token = (
            ControlToken.objects.select_for_update()
            .filter(
                pk=request.auth.pk,
                user_id=request.user.pk,
                name="Dashboard session",
                dashboard_without_mfa=False,
                created_at__gt=now - timedelta(minutes=20),
                mfa_verified_at__gt=now - timedelta(minutes=20),
            )
            .first()
        )
        if (
            token is None
            or not token.is_usable()
            or token.mfa_verified_at is None
            or not UserMFA.objects.select_for_update()
            .filter(
                user_id=request.user.pk,
                confirmed_at__isnull=False,
                confirmed_at__lte=token.mfa_verified_at,
            )
            .exists()
        ):
            raise PermissionDenied(
                "Sign in again with your authenticator to manage client certificates."
            )
        _lock_saml_write_scope(token, member, project)
    return project


def _scope(request, project_id, destination_id, *, write):
    project = mtls_project_scope(request, project_id, write=write)
    destinations = Endpoint.objects.filter(
        pk=destination_id,
        project_id=project.pk,
        transport=Endpoint.Transport.HTTP,
    )
    if write:
        destinations = destinations.select_for_update()
    endpoint = get_object_or_404(destinations)
    return project, endpoint, mtls_contract(project)


def _activation_available(project, contract):
    return authority_deadline(project, contract, direction="outbound") is not None


def _status(endpoint, credential, contract):
    state = "not_configured"
    if credential is not None:
        if credential.revoked_at is not None:
            state = "revoked"
        elif credential.receiver_url_digest != receiver_url_digest(endpoint.url):
            state = "receiver_changed"
        elif (
            contract is None
            or credential.enterprise_contract_id != contract.pk
            or not credential.valid_from <= timezone.now() < credential.valid_until
        ):
            state = "expired"
        else:
            state = "prepared"
    now = timezone.now()
    authority = authority_deadline(endpoint.project, contract, direction="outbound", now=now)
    projection = (
        min(credential.projection_verified_until, authority, credential.valid_until)
        if state == "prepared" and endpoint.is_active and credential.required_at and authority
        and credential.projection_verified_generation == credential.generation
        and credential.projection_verified_until and credential.projection_verified_until > now
        else None
    )
    data = {
        "entitled": contract is not None,
        "state": state,
        # Sticky requirement is not evidence of successful delivery.
        "required": bool(credential and credential.required_at),
        "activation_available": authority is not None,
        "activation_pending": bool(
            credential and credential.activation_requested_at and not credential.required_at
        ),
        "delivery_authentication_enforced": projection is not None,
        "projection_verified_until": projection,
        "fingerprint": credential.certificate_fingerprint if credential else None,
        "valid_until": credential.valid_until if credential else None,
        "updated_at": credential.updated_at if credential else None,
    }
    return Response(data, headers={"Cache-Control": "private, no-store"})


@method_decorator(sensitive_post_parameters(), name="dispatch")
class DestinationMTLSPreparationView(ControlPlaneAuthenticatedView):
    parser_classes = [JSONParser]

    @extend_schema(responses={200: dict})
    def get(self, request, project_id, destination_id):
        _, endpoint, entitled = _scope(request, project_id, destination_id, write=False)
        credential = EndpointMTLSCredential.objects.filter(endpoint=endpoint).first()
        return _status(endpoint, credential, entitled)

    @extend_schema(request=MTLSPreparationInput, responses={200: dict})
    @transaction.atomic
    @sensitive_variables("serializer", "ciphertext")
    def put(self, request, project_id, destination_id):
        project, endpoint, entitled = _scope(request, project_id, destination_id, write=True)
        if entitled is None:
            raise PermissionDenied("An approved custom-contract mTLS entitlement is required.")
        try:
            require_https_receiver(endpoint.url)
        except ValueError, DjangoValidationError:
            raise serializers.ValidationError(
                "Client certificates require HTTPS on port 443.",
            ) from None
        serializer = MTLSPreparationInput(data=request.data)
        serializer.is_valid(raise_exception=True)
        generation = uuid.uuid4()
        metadata = serializer.metadata
        try:
            ciphertext = encrypt_client_identity(
                endpoint,
                generation,
                enterprise_contract_id=entitled.pk,
                **serializer.validated_data,
            )
        except ImproperlyConfigured:
            raise MTLSPreparationUnavailable from None
        credential, _ = EndpointMTLSCredential.objects.update_or_create(
            endpoint=endpoint,
            defaults={
                "generation": generation,
                "enterprise_contract": entitled,
                "credential_ciphertext": ciphertext,
                "certificate_fingerprint": metadata.fingerprint,
                "receiver_url_digest": receiver_url_digest(endpoint.url),
                "valid_from": metadata.valid_from,
                "valid_until": metadata.valid_until,
                "revoked_at": None,
            },
        )
        WorkspaceAuditEvent.objects.create(
            account_id=project.account_id,
            actor=request.user,
            action="mtls.credential.prepared",
            subject=str(endpoint.pk),
            metadata={"generation": str(generation)},
        )
        return _status(endpoint, credential, entitled)

    @extend_schema(request=None, responses={202: dict})
    @transaction.atomic
    def post(self, request, project_id, destination_id):
        project, endpoint, entitled = _scope(request, project_id, destination_id, write=True)
        if request.data:
            raise serializers.ValidationError("No request body is accepted.")
        if entitled is None:
            raise PermissionDenied("An approved Enterprise mTLS entitlement is required.")
        if endpoint.is_active:
            raise serializers.ValidationError("Pause the destination before requiring mTLS.")
        now = timezone.now()
        credential = EndpointMTLSCredential.objects.select_for_update().filter(
            endpoint=endpoint, enterprise_contract_id=entitled.pk,
            revoked_at__isnull=True, receiver_url_digest=receiver_url_digest(endpoint.url),
            valid_from__lte=now, valid_until__gt=now,
        ).first()
        if credential is None:
            raise serializers.ValidationError("Prepare a valid client identity first.")
        if not credential.required_at and not credential.activation_requested_at:
            if not _activation_available(project, entitled):
                raise MTLSPreparationUnavailable("Trusted delivery authority is not yet ready.")
            credential.activation_requested_at = now
            credential.save(update_fields=["activation_requested_at"])
            WorkspaceAuditEvent.objects.create(
                account_id=project.account_id, actor=request.user,
                action="mtls.activation.requested", subject=str(endpoint.pk),
                metadata={"generation": str(credential.generation)},
            )
        result = _status(endpoint, credential, entitled)
        result.status_code = 202 if not credential.required_at else 200
        return result

    @extend_schema(request=None, responses={200: dict})
    @transaction.atomic
    def delete(self, request, project_id, destination_id):
        project, endpoint, entitled = _scope(request, project_id, destination_id, write=True)
        credential = (
            EndpointMTLSCredential.objects.select_for_update()
            .filter(
                endpoint=endpoint,
            )
            .first()
        )
        if credential is not None and credential.revoked_at is None:
            credential.credential_ciphertext = ""
            credential.revoked_at = timezone.now()
            credential.save(update_fields=["credential_ciphertext", "revoked_at", "updated_at"])
            WorkspaceAuditEvent.objects.create(
                account_id=project.account_id,
                actor=request.user,
                action="mtls.credential.revoked",
                subject=str(endpoint.pk),
                metadata={"generation": str(credential.generation)},
            )
        return _status(endpoint, credential, entitled)
