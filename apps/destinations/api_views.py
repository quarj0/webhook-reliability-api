"""Control-token authenticated destination management.

Existing delivery API-key endpoints remain unchanged. All lookups are project-scoped.
"""

import hmac
import secrets
from datetime import timedelta
from uuid import UUID

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import DatabaseError, transaction
from django.db.models.deletion import ProtectedError
from django.http import Http404
from django.shortcuts import get_object_or_404
from django.utils import timezone
from drf_spectacular.utils import extend_schema
from rest_framework import serializers, status
from rest_framework.exceptions import AuthenticationFailed, PermissionDenied
from rest_framework.pagination import PageNumberPagination
from rest_framework.response import Response

from apps.billing.destination_capacity import destination_capacity
from apps.billing.workspace_entitlements import feature_tier, lock_workspace
from apps.controlplane.access import get_project_membership, require_role
from apps.controlplane.authentication import ControlPlaneTokenAuthentication
from apps.controlplane.base import ControlPlaneAuthenticatedView
from apps.controlplane.models import AccountMembership, ControlToken, UserMFA, WorkspaceAuditEvent
from apps.destinations.auto_replay import runtime_replay_receipt, validate_auto_replay_configuration
from apps.destinations.capabilities import (
    atomic_destination_contract_available,
    go_destination_payload_available,
)
from apps.destinations.go_test import go_destination_test_available
from apps.destinations.models import DestinationSecretChallenge
from apps.destinations.polling_destinations import (
    create_polling_destination,
    polling_destination_capability,
    update_polling_destination,
)
from apps.destinations.reachability import require_reachable_destination
from apps.events.go_history import uses_go_history
from apps.ingress.models import EndpointDeliveryContract
from apps.ingress.serializers import EndpointDeliveryContractSerializer
from apps.security.mfa import check_code
from apps.security.mfa_policy import deferred_enrollment
from apps.security.passwordless import _mail, digest, email_address, require_secure_transport
from apps.security.saml_scope import _validated_saml_scope
from apps.webhooks.models import Account, Endpoint, Project, generate_signing_secret
from apps.webhooks.serializers import (
    EndpointCreateSerializer,
    EndpointSecretRotationSerializer,
    EndpointSerializer,
)


class DestinationPagination(PageNumberPagination):
    page_size = 50


class DestinationProvisionSerializer(EndpointCreateSerializer):
    delivery_contract = EndpointDeliveryContractSerializer(required=False, write_only=True)
    auto_replay_trigger = serializers.ChoiceField(
        choices=Endpoint.AutoReplayTrigger.choices, required=False, write_only=True,
    )
    auto_replay_max_replays = serializers.IntegerField(
        min_value=1, max_value=10, required=False, write_only=True,
    )

    class Meta(EndpointCreateSerializer.Meta):
        fields = [
            *EndpointCreateSerializer.Meta.fields, "delivery_contract",
            "auto_replay_trigger", "auto_replay_max_replays",
        ]

    def validate(self, attrs):
        attrs = super().validate(attrs)
        configurable = {"auto_replay_trigger", "auto_replay_max_replays"} & set(attrs)
        if configurable and not (
            configurable == {"auto_replay_trigger", "auto_replay_max_replays"}
            and self.initial_data.get("auto_replay_enabled") is True
            and type(self.initial_data.get("auto_replay_max_replays")) is int
        ):
            raise serializers.ValidationError({
                "auto_replay_enabled": (
                    "Enable automatic replay and choose both a trigger and an integer replay cap."
                ),
            })
        return attrs

    def validate_delivery_contract(self, value):
        # An explicitly supplied contract must not silently discard a credential.
        if value.get("auth_mode", "signed") == "signed" and value.get("credential"):
            raise serializers.ValidationError("Signed-only delivery does not use a receiver token.")
        if value.get("payload_format", "envelope") != "mapped" and value.get("field_map"):
            raise serializers.ValidationError("Field mapping requires mapped delivery.")
        return value

    @transaction.atomic
    def create(self, validated_data):
        contract_data = validated_data.pop("delivery_contract", None)
        if "auto_replay_trigger" in validated_data:
            project = validated_data["project"]
            plan = feature_tier(project.account_id)
            if runtime_replay_receipt(project, plan) is None:
                raise PermissionDenied("This project has no verified configurable replay runtime.")
            try:
                config = validate_auto_replay_configuration(
                    plan, validated_data["auto_replay_trigger"],
                    validated_data["auto_replay_max_replays"],
                )
            except DjangoValidationError as exc:
                raise serializers.ValidationError(
                    exc.message_dict if hasattr(exc, "message_dict") else exc.messages,
                ) from None
            validated_data["auto_replay_trigger"] = config.trigger
            validated_data["auto_replay_max_replays"] = config.max_replays_per_event
        endpoint = super().create(validated_data)
        if contract_data is not None:
            EndpointDeliveryContractSerializer().create({
                **contract_data, "endpoint": endpoint,
            })
        return endpoint


def locked_registration_authority(request, project):
    # The workspace lock serializes plan changes. Other authority locks are
    # nonblocking to avoid deadlocks with account/session revocation.
    lock_workspace(project.account_id, require_active=True)
    try:
        with transaction.atomic():
            current = get_object_or_404(
                Project.objects.select_for_update(nowait=True, of=("self",))
                .select_related("account"),
                pk=project.pk, account_id=project.account_id, is_active=True,
                account__is_active=True,
            )
            membership = get_object_or_404(
                AccountMembership.objects.select_for_update(nowait=True),
                account_id=current.account_id, user=request.user, is_active=True,
            )
            require_role(membership, AccountMembership.Role.DEVELOPER)
            token = (
                ControlToken.objects.select_for_update(nowait=True).select_related("user")
                .filter(pk=getattr(request.auth, "pk", None), user_id=request.user.pk)
                .first()
            )
            if token is None or not token.is_usable():
                raise AuthenticationFailed("Invalid or revoked control-plane session.")
            verified = ControlPlaneTokenAuthentication().authenticate(
                request, touch_last_used=False,
            )
            if verified is None or verified[1].pk != token.pk:
                raise AuthenticationFailed("Invalid or revoked control-plane session.")
            if token.login_method == ControlToken.LoginMethod.SAML:
                if getattr(verified[1], "saml_account_id", None) != current.account_id:
                    raise PermissionDenied("This workspace is outside the SAML session.")
                _validated_saml_scope(
                    token, lock=True, account_id=current.account_id, membership_id=membership.pk,
                )
            return current
    except DatabaseError:
        raise PermissionDenied("Current registration authorization is unavailable.") from None


class DestinationListView(ControlPlaneAuthenticatedView):
    @extend_schema(responses=EndpointSerializer(many=True))
    def get(self, request, project_id):
        project, member = get_project_membership(request.user, project_id)
        queryset = Endpoint.objects.filter(project=project).order_by("-created_at")
        paginator = DestinationPagination()
        page = paginator.paginate_queryset(queryset, request, view=self)
        response = paginator.get_paginated_response(
            EndpointSerializer(page, many=True).data
        )
        response["Cache-Control"] = "private, no-store"
        response["X-Hookstride-Go-Destination-Test"] = (
            "1" if go_destination_test_available(project) and member.role in {
                AccountMembership.Role.OWNER,
                AccountMembership.Role.ADMIN,
                AccountMembership.Role.DEVELOPER,
            } else "0"
        )
        response["X-Hookstride-Test-Studio"] = (
            "v1" if response["X-Hookstride-Go-Destination-Test"] == "1" else "0"
        )
        if project.django_admission_epoch and settings.WEBHOOK_SIGNING_WRITE_MODE == "encrypted":
            response["X-Hookstride-Standard-Webhooks"] = "1"
        if request.path.startswith("/control/v2/") and member.role in {
            AccountMembership.Role.OWNER, AccountMembership.Role.ADMIN,
            AccountMembership.Role.DEVELOPER,
        }:
            polling_limit = polling_destination_capability(project)
            if polling_limit:
                response["X-Hookstride-Polling-Consumer-Group-Limit"] = str(polling_limit)
        capacity = destination_capacity(project)
        if capacity is not None:
            response["X-Hookstride-Active-Destination-Count"] = str(capacity[0])
            response["X-Hookstride-Active-Destination-Limit"] = str(capacity[1])
        return response

    @extend_schema(
        request=DestinationProvisionSerializer, responses={201: EndpointCreateSerializer}
    )
    def post(self, request, project_id):
        project, membership = get_project_membership(request.user, project_id)
        require_role(membership, AccountMembership.Role.DEVELOPER)
        if request.data.get("transport") == Endpoint.Transport.POLLING:
            destination = create_polling_destination(request, project_id)
            # Consumer inventory follows the trusted asynchronous projection.
            # No HTTP secret, fake credential or provisional group is exposed.
            return Response(
                {"destination": EndpointSerializer(destination).data},
                status=status.HTTP_201_CREATED,
                headers={"Cache-Control": "private, no-store"},
            )
        serializer = DestinationProvisionSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        if "delivery_contract" in serializer.validated_data and not (
            atomic_destination_contract_available(project)
        ):
            raise serializers.ValidationError({
                "delivery_contract": (
                    "Atomic delivery configuration is unavailable for this project."
                ),
            })
        require_reachable_destination(project, serializer.validated_data["url"])
        # Keep the endpoint, contract and response materialization in one transaction.
        with transaction.atomic():
            if "auto_replay_enabled" in serializer.validated_data:
                project = locked_registration_authority(request, project)
                if "delivery_contract" in serializer.validated_data and not (
                    atomic_destination_contract_available(project)
                ):
                    raise serializers.ValidationError({
                        "delivery_contract": (
                            "Atomic delivery configuration is unavailable for this project."
                        ),
                    })
            endpoint = serializer.save(project=project)
            payload = {
                "destination": EndpointSerializer(endpoint).data,
                "signing_secret": endpoint.signing_secret,
            }
            if "delivery_contract" in serializer.validated_data:
                payload["delivery_contract"] = EndpointDeliveryContractSerializer(
                    EndpointDeliveryContract.objects.get(endpoint=endpoint),
                ).data
        # Signing secrets are never returned by list or detail GET.
        return Response(
            payload,
            status=status.HTTP_201_CREATED,
            headers={"Cache-Control": "private, no-store"},
        )


class DestinationDetailView(ControlPlaneAuthenticatedView):
    @extend_schema(responses=EndpointSerializer)
    def get(self, request, project_id, destination_id):
        project, _ = get_project_membership(request.user, project_id)
        endpoint = get_object_or_404(Endpoint, pk=destination_id, project=project)
        return Response(EndpointSerializer(endpoint).data)

    @extend_schema(request=EndpointSerializer, responses=EndpointSerializer)
    def patch(self, request, project_id, destination_id):
        project, membership = get_project_membership(request.user, project_id)
        require_role(membership, AccountMembership.Role.DEVELOPER)
        endpoint = get_object_or_404(Endpoint, pk=destination_id, project=project)
        if endpoint.transport == Endpoint.Transport.POLLING:
            destination = update_polling_destination(request, project_id, destination_id)
            return Response(EndpointSerializer(destination).data)
        serializer = EndpointSerializer(endpoint, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        new_url = serializer.validated_data.get("url")
        if new_url is not None and new_url != endpoint.url:
            require_reachable_destination(project, new_url)
        serializer.save()
        return Response(serializer.data)

    @extend_schema(request=None, responses={204: None, 409: dict})
    @transaction.atomic
    def delete(self, request, project_id, destination_id):
        project, membership = get_project_membership(request.user, project_id)
        require_role(membership, AccountMembership.Role.DEVELOPER)
        endpoint = get_object_or_404(
            Endpoint.objects.select_for_update(),
            pk=destination_id,
            project=project,
        )
        if endpoint.transport == Endpoint.Transport.POLLING:
            return Response(
                {"detail": "Pause this polling stream to preserve consumer offsets and history."},
                status=status.HTTP_409_CONFLICT,
            )
        try:
            endpoint.delete()
        except ProtectedError:
            return Response(
                {
                    "detail": (
                        "This destination has existing deliveries or routing references. "
                        "Pause it instead to preserve history."
                    )
                },
                status=status.HTTP_409_CONFLICT,
            )
        return Response(status=status.HTTP_204_NO_CONTENT)


class DestinationRotateSecretView(ControlPlaneAuthenticatedView):
    @extend_schema(request=None, responses={200: EndpointSecretRotationSerializer})
    def post(self, request, project_id, destination_id):
        # Browser sessions must not bypass the fresh-login and revision
        # confirmation on the dedicated dashboard action through this older API.
        if isinstance(request.auth, ControlToken) and request.auth.name == "Dashboard session":
            raise PermissionDenied("Use the dedicated dashboard signing-secret rotation action.")
        project, membership = get_project_membership(request.user, project_id)
        require_role(membership, AccountMembership.Role.DEVELOPER)
        endpoint = get_object_or_404(
            Endpoint, pk=destination_id, project=project, transport=Endpoint.Transport.HTTP,
        )
        endpoint.signing_secret = generate_signing_secret(endpoint.signing_protocol)
        endpoint.save(update_fields=["signing_secret", "updated_at"])
        return Response(
            {"endpoint": str(endpoint.pk), "signing_secret": endpoint.signing_secret},
            headers={"Cache-Control": "private, no-store"},
        )


class DashboardDestinationSecretRotationSerializer(serializers.Serializer):
    confirm = serializers.BooleanField()
    expected_updated_at = serializers.DateTimeField()

    def validate_confirm(self, value):
        if value is not True:
            raise serializers.ValidationError("Confirm rotation before continuing.")
        return value


class DashboardDestinationSecretView(ControlPlaneAuthenticatedView):
    """Explicit current browser-session authority, never a list/key API."""

    def finalize_response(self, request, response, *args, **kwargs):
        response = super().finalize_response(request, response, *args, **kwargs)
        response["Cache-Control"] = "private, no-store"
        response["Pragma"] = "no-cache"
        return response

    def locked_destination(self, request, project_id, destination_id):
        if not request.path.startswith("/control/v2/"):
            raise Http404
        first, membership = get_project_membership(request.user, project_id)
        require_role(membership, AccountMembership.Role.DEVELOPER)
        if first.environment != Project.Environment.PRODUCTION:
            raise Http404
        if not isinstance(request.auth, ControlToken):
            raise PermissionDenied("A current dashboard session is required.")
        try:
            with transaction.atomic():
                get_object_or_404(
                    Account.objects.select_for_update(nowait=True, no_key=True),
                    pk=first.account_id, is_active=True,
                )
                project = get_object_or_404(
                    Project.objects.select_for_update(nowait=True),
                    pk=project_id, account_id=first.account_id, is_active=True,
                    environment=Project.Environment.PRODUCTION,
                )
                member = get_object_or_404(
                    AccountMembership.objects.select_for_update(nowait=True),
                    account_id=project.account_id, user_id=request.user.pk, is_active=True,
                )
                require_role(member, AccountMembership.Role.DEVELOPER)
                token = (
                    ControlToken.objects.select_related("user")
                    .select_for_update(nowait=True)
                    .filter(
                        pk=request.auth.pk, user_id=request.user.pk,
                        name="Dashboard session", purpose="",
                    ).first()
                )
                now = timezone.now()
                recent = now - timedelta(minutes=15)
                if token is None:
                    raise PermissionDenied("A current dashboard session is required.")
                if (
                    not token.is_usable()
                    or token.login_method not in ControlToken.LoginMethod.values
                    or token.created_at > now
                ):
                    raise AuthenticationFailed("Sign in again to continue.")
                mfa = UserMFA.objects.select_for_update(nowait=True).filter(user=token.user).first()
                if token.dashboard_without_mfa and deferred_enrollment(token.user):
                    method = "email"
                    fresh = token.created_at >= recent
                elif (
                    mfa is not None and mfa.confirmed_at is not None
                    and token.mfa_verified_at is not None
                    and mfa.confirmed_at <= token.mfa_verified_at <= now
                ):
                    method = "totp"
                    fresh = token.created_at >= recent and token.mfa_verified_at >= recent
                else:
                    raise AuthenticationFailed("Sign in again to continue.")
                if token.login_method == ControlToken.LoginMethod.SAML:
                    if getattr(request.auth, "saml_account_id", None) != project.account_id:
                        raise PermissionDenied("This workspace is outside the SAML session.")
                    _validated_saml_scope(
                        token, lock=True, account_id=project.account_id, membership_id=member.pk,
                    )
                endpoint = get_object_or_404(
                    Endpoint.objects.select_for_update(nowait=True),
                    pk=destination_id, project=project, transport=Endpoint.Transport.HTTP,
                )
                return project, endpoint, token, member, mfa, method, fresh
        except DatabaseError:
            raise PermissionDenied("The current dashboard session is unavailable.") from None

    @staticmethod
    def identity(token, method):
        address = email_address(token.user.email)
        if method == "email" and (not address or email_address(token.user.username) != address):
            raise PermissionDenied("The account email identity is unavailable.")
        return address, digest("destination-secret-identity:" + address + ":" + token.user.username)

    def authorize_operation(self, request, authority, operation):
        project, endpoint, token, member, mfa, method, fresh = authority
        supplied = "challenge" in request.data or "code" in request.data
        if fresh and not supplied:
            return None
        if not supplied:
            return Response({
                "detail": "Verify this action inside your dashboard.",
                "code": "DESTINATION_REAUTH_REQUIRED", "method": method,
            }, status=403)
        require_secure_transport(request._request)
        try:
            challenge_id = UUID(str(request.data.get("challenge")))
        except (ValueError, TypeError):
            return Response({"detail": "Invalid or expired verification."}, status=403)
        now = timezone.now()
        _, identity = self.identity(token, method)
        challenge = DestinationSecretChallenge.objects.select_for_update(nowait=True).filter(
            pk=challenge_id, session=token, endpoint=endpoint,
            account_id=project.account_id, project_id=project.pk,
            membership_id=member.pk, membership_updated_at=member.updated_at,
            endpoint_revision=endpoint.updated_at, operation=operation, method=method,
            identity_digest=identity, mfa_confirmed_at=mfa.confirmed_at,
            expires_at__gt=now, used_at__isnull=True, attempts__lt=5,
        ).first()
        if challenge is None:
            return Response({"detail": "Invalid or expired verification."}, status=403)
        code = request.data.get("code")
        challenge.attempts += 1
        valid = isinstance(code, str) and code.isascii() and code.isdigit()
        if valid and method == "totp" and len(code) == 6:
            try:
                check_code(token.user, code)
            except serializers.ValidationError:
                valid = False
        elif valid and method == "email" and len(code) == 8:
            valid = hmac.compare_digest(
                challenge.code_digest, digest(f"destination-secret:{challenge.pk}:{code}"),
            )
        else:
            valid = False
        if valid or challenge.attempts >= 5:
            challenge.used_at = now
            challenge.code_digest = ""
        challenge.save(update_fields=["attempts", "used_at", "code_digest"])
        if not valid:
            return Response({"detail": "Invalid or expired verification."}, status=403)
        return None

    @staticmethod
    def audit(request, project, endpoint, action):
        WorkspaceAuditEvent.objects.create(
            account_id=project.account_id, actor=request.user, action=action,
            subject=str(endpoint.pk), metadata={"project_id": str(project.pk)},
        )


class DestinationDashboardSecretChallengeView(DashboardDestinationSecretView):
    @extend_schema(request=dict, responses={201: dict})
    def post(self, request, project_id, destination_id):
        require_secure_transport(request._request)
        if (
            not isinstance(request.data, dict)
            or request.data.get("operation") not in ("reveal", "rotate")
            or (request.data["operation"] == "reveal"
                and set(request.data) != {"operation", "expected_updated_at"})
            or (request.data["operation"] == "rotate" and (
                set(request.data) != {"operation", "expected_updated_at", "confirm"}
                or request.data["confirm"] is not True
            ))
        ):
            raise serializers.ValidationError("Exact destination verification request required.")
        revision = serializers.DateTimeField().run_validation(request.data["expected_updated_at"])
        operation = request.data["operation"]
        with transaction.atomic():
            project, endpoint, token, member, mfa, method, fresh = self.locked_destination(
                request, project_id, destination_id,
            )
            if endpoint.updated_at != revision:
                return Response(
                    {"detail": "Destination changed. Refresh before verification."}, status=409,
                )
            if fresh:
                return Response(
                    {"detail": "Verification is not required. Retry the action."}, status=409,
                )
            address, identity = self.identity(token, method)
            now = timezone.now()
            recent = DestinationSecretChallenge.objects.filter(
                session__user=token.user, created_at__gte=now-timedelta(minutes=10),
            )
            if recent.count() >= 5 or recent.filter(
                created_at__gte=now-timedelta(seconds=60),
            ).exists():
                return Response(
                    {"detail": "Wait before requesting another verification."}, status=429,
                )
            expired = list(DestinationSecretChallenge.objects.filter(
                session__user=token.user, expires_at__lt=now-timedelta(days=1),
            ).order_by("expires_at").values_list("pk", flat=True)[:100])
            if expired:
                DestinationSecretChallenge.objects.filter(pk__in=expired).delete()
            challenge = DestinationSecretChallenge.objects.create(
                session=token, endpoint=endpoint, account_id=project.account_id,
                project_id=project.pk, membership_id=member.pk,
                membership_updated_at=member.updated_at, endpoint_revision=revision,
                operation=operation, method=method, identity_digest=identity,
                mfa_confirmed_at=mfa.confirmed_at, expires_at=now+timedelta(minutes=5),
            )
            if method == "email":
                code = "".join(secrets.choice("0123456789") for _ in range(8))
                challenge.code_digest = digest(f"destination-secret:{challenge.pk}:{code}")
                challenge.save(update_fields=["code_digest"])
        if method == "email":
            try:
                _mail(
                    address, "Verify your Hookstride destination action",
                    f"Your destination verification code is {code}. It expires in 5 minutes. "
                    "If you did not request this action, ignore this message.",
                )
            except (ImproperlyConfigured, serializers.ValidationError):
                DestinationSecretChallenge.objects.filter(pk=challenge.pk).update(
                    used_at=timezone.now(), code_digest="",
                )
                return Response({"detail": "Verification email unavailable."}, status=503)
        return Response({
            "challenge": str(challenge.pk), "method": method, "expires_in": 300,
        }, status=201)


class DestinationDashboardRevealSecretView(DashboardDestinationSecretView):
    @extend_schema(request=None, responses={200: EndpointSecretRotationSerializer})
    @transaction.atomic
    def post(self, request, project_id, destination_id):
        if not isinstance(request.data, dict) or set(request.data) not in (
            set(), {"challenge", "code"},
        ):
            raise serializers.ValidationError("An exact verification request is required.")
        authority = self.locked_destination(request, project_id, destination_id)
        project, endpoint = authority[:2]
        refusal = self.authorize_operation(request, authority, "reveal")
        if refusal is not None:
            return refusal
        try:
            secret = endpoint.signing_secret
        except (ValueError, ImproperlyConfigured):
            return Response(
                {"detail": "The destination signing secret is unavailable."},
                status=status.HTTP_409_CONFLICT,
            )
        self.audit(request, project, endpoint, "destination_signing_secret_revealed")
        return Response({"endpoint": str(endpoint.pk), "signing_secret": secret})


class DestinationDashboardRotateSecretView(DashboardDestinationSecretView):
    @extend_schema(request=DashboardDestinationSecretRotationSerializer, responses={200: dict})
    @transaction.atomic
    def post(self, request, project_id, destination_id):
        if (
            not isinstance(request.data, dict)
            or set(request.data) not in (
                {"confirm", "expected_updated_at"},
                {"confirm", "expected_updated_at", "challenge", "code"},
            )
            or request.data["confirm"] is not True
        ):
            raise serializers.ValidationError("Exact rotation confirmation is required.")
        serializer = DashboardDestinationSecretRotationSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        authority = self.locked_destination(request, project_id, destination_id)
        project, endpoint = authority[:2]
        if endpoint.updated_at != serializer.validated_data["expected_updated_at"]:
            return Response(
                {"detail": "Destination changed. Refresh and verify its current secret."},
                status=status.HTTP_409_CONFLICT,
            )
        refusal = self.authorize_operation(request, authority, "rotate")
        if refusal is not None:
            return refusal
        try:
            endpoint.signing_secret = generate_signing_secret(endpoint.signing_protocol)
            endpoint.save(update_fields=["signing_secret", "updated_at"])
        except (ValueError, ImproperlyConfigured):
            transaction.set_rollback(True)
            return Response(
                {"detail": "The destination signing secret could not be rotated."},
                status=status.HTTP_409_CONFLICT,
            )
        self.audit(request, project, endpoint, "destination_signing_secret_rotated")
        return Response({
            "endpoint": str(endpoint.pk),
            "updated_at": endpoint.updated_at,
            # Source commit is not proof that the asynchronous Go projection
            # has consumed the new signing configuration.
            "projection_state": "pending" if uses_go_history(project) else "not_required",
        })


class DestinationDeliveryContractView(ControlPlaneAuthenticatedView):
    """Manage per-destination payload and header authentication without exposing credentials."""

    @extend_schema(responses={200: dict})
    def get(self, request, project_id, destination_id):
        if not settings.WEBHOOK_INGRESS_ENABLED:
            raise Http404
        project, _ = get_project_membership(request.user, project_id)
        if uses_go_history(project) and not go_destination_payload_available(project):
            raise Http404
        endpoint = get_object_or_404(
            Endpoint, pk=destination_id, project=project, transport=Endpoint.Transport.HTTP,
        )
        contract = EndpointDeliveryContract.objects.filter(endpoint=endpoint).first()
        if contract:
            return Response(EndpointDeliveryContractSerializer(contract).data)
        return Response(
            {
                "endpoint": str(endpoint.pk),
                "payload_format": "envelope",
                "field_map": {},
                "auth_mode": "signed",
                "credential_configured": False,
            }
        )

    @extend_schema(request=EndpointDeliveryContractSerializer, responses={200: dict})
    @transaction.atomic
    def post(self, request, project_id, destination_id):
        if not settings.WEBHOOK_INGRESS_ENABLED:
            raise Http404
        project, member = get_project_membership(request.user, project_id)
        require_role(member, AccountMembership.Role.DEVELOPER)
        if uses_go_history(project) and not go_destination_payload_available(project):
            raise Http404
        endpoint = get_object_or_404(
            Endpoint.objects.select_for_update(),
            pk=destination_id,
            project=project, transport=Endpoint.Transport.HTTP,
        )
        contract = EndpointDeliveryContract.objects.filter(endpoint=endpoint).first()
        serializer = EndpointDeliveryContractSerializer(
            instance=contract,
            data=request.data,
            partial=contract is not None,
        )
        serializer.is_valid(raise_exception=True)
        contract = serializer.save(endpoint=endpoint)
        return Response(EndpointDeliveryContractSerializer(contract).data)
