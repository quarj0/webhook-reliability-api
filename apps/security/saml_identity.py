"""Explicit owner-managed assignment of persistent SAML subjects.

Only the workspace's existing active membership receives a subject binding.
There is no user lookup or creation by IdP email.
"""

import hashlib

from django.db import IntegrityError, OperationalError, transaction
from django.shortcuts import get_object_or_404
from django.utils import timezone
from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response

from apps.controlplane.base import ControlPlaneAuthenticatedView
from apps.controlplane.models import AccountMembership, WorkspaceAuditEvent
from apps.security.models import WorkspaceSAMLBinding
from apps.security.saml_configuration import _authorize
from apps.security.saml_entitlement import saml_contract


def subject_digest(value):
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def binding_is_current(binding, now=None):
    now = now or timezone.now()
    config = binding.configuration
    member = binding.membership
    return (
        config.account_id == member.account_id
        and config.account.is_active
        and member.is_active
        and member.user.is_active
        and not member.user.is_staff
        and not member.user.is_superuser
        and config.revision == binding.configuration_revision
        and config.updated_at == binding.trust_updated_at
        and member.updated_at == binding.membership_updated_at
        and binding.invalidated_at is None
        and saml_contract(config, now=now) is not None
        and config.certificate_expires_at
        and now < config.certificate_expires_at
    )


class SAMLBindingInput(serializers.Serializer):
    subject = serializers.CharField(max_length=512, trim_whitespace=False, write_only=True)

    def to_internal_value(self, data):
        if not isinstance(data, dict) or set(data) != {"subject"}:
            raise serializers.ValidationError("Provide only an immutable IdP persistent subject.")
        return super().to_internal_value(data)

    def validate_subject(self, value):
        if value != value.strip() or any(ord(c) < 32 or ord(c) == 127 for c in value):
            raise serializers.ValidationError("Provide an exact printable persistent subject.")
        return value


class SAMLBindingSummary(serializers.Serializer):
    membership_id = serializers.UUIDField()
    bound = serializers.BooleanField()


class WorkspaceSAMLBindingView(ControlPlaneAuthenticatedView):
    def _member(self, config, member_id, *, lock=False):
        members = AccountMembership.objects.filter(
            account_id=config.account_id,
            account__is_active=True,
            is_active=True,
            user__is_active=True,
            user__is_staff=False,
            user__is_superuser=False,
            pk=member_id,
        )
        if lock:
            # The actor and workspace are already locked. A different member
            # may be holding their user row while waiting for this workspace.
            # Fail closed on that contention rather than inverting the order.
            try:
                with transaction.atomic():
                    return get_object_or_404(members.select_for_update(nowait=True))
            except OperationalError:
                raise ValidationError("Workspace membership is busy. Retry the change.") from None
        return get_object_or_404(members)

    @extend_schema(responses=SAMLBindingSummary)
    def get(self, request, account_id, member_id):
        config = _authorize(request, account_id)
        member = self._member(config, member_id)
        binding = WorkspaceSAMLBinding.objects.filter(
            membership=member,
            configuration=config,
        ).first()
        return Response(
            {
                "membership_id": member.pk,
                "bound": bool(binding and binding_is_current(binding)),
            },
            headers={"Cache-Control": "private, no-store"},
        )

    @extend_schema(request=SAMLBindingInput, responses=SAMLBindingSummary)
    @transaction.atomic
    def put(self, request, account_id, member_id):
        config = _authorize(request, account_id, lock=True)
        member = self._member(config, member_id, lock=True)
        if not config.certificate_expires_at or config.certificate_expires_at <= timezone.now():
            raise ValidationError("Configure a current IdP signing certificate first.")
        data = SAMLBindingInput(data=request.data)
        data.is_valid(raise_exception=True)
        try:
            with transaction.atomic():
                # Delete prior proof and sessions via cascade, including a
                # stale binding restored under the same persistent subject.
                WorkspaceSAMLBinding.objects.filter(membership=member).delete()
                WorkspaceSAMLBinding.objects.create(
                    membership=member,
                    configuration=config,
                    configuration_revision=config.revision,
                    trust_updated_at=config.updated_at,
                    membership_updated_at=member.updated_at,
                    subject_digest=subject_digest(data.validated_data["subject"]),
                )
        except IntegrityError:
            raise ValidationError("That persistent subject is unavailable.") from None
        WorkspaceAuditEvent.objects.create(
            account_id=config.account_id,
            actor=request.user,
            action="saml.subject.bound",
            subject=str(member.pk),
        )
        return Response(
            {"membership_id": member.pk, "bound": True},
            headers={"Cache-Control": "private, no-store"},
        )

    @extend_schema(responses={204: None})
    @transaction.atomic
    def delete(self, request, account_id, member_id):
        config = _authorize(request, account_id, lock=True)
        # Permit revocation even if the membership is currently inactive.
        member = get_object_or_404(
            AccountMembership.objects.select_for_update(),
            account_id=config.account_id,
            pk=member_id,
        )
        WorkspaceSAMLBinding.objects.filter(membership=member, configuration=config).delete()
        WorkspaceAuditEvent.objects.create(
            account_id=config.account_id,
            actor=request.user,
            action="saml.subject.unbound",
            subject=str(member.pk),
        )
        return Response(status=204, headers={"Cache-Control": "private, no-store"})
