"""Dormant commissioning contract without a public endpoint or publisher."""

from dataclasses import dataclass
from datetime import datetime, timedelta
from uuid import UUID

from django.contrib.auth import get_user_model
from django.db import transaction
from django.utils import timezone

from apps.controlplane.models import AccountMembership
from apps.ingress.models import (
    TestingCommissioningBinding,
    TestingCommissioningIntent,
    TestingCommissioningOutbox,
)
from apps.webhooks.models import Account, Project

CONTRACT_VERSION = 1
SUPPORTED_POLICY_VERSIONS = frozenset({1})
INTENT_TTL = timedelta(minutes=5)
ALLOWED_ROLES = frozenset({AccountMembership.Role.OWNER, AccountMembership.Role.ADMIN})


class TestingCommissioningDenied(Exception):
    """Scope, environment, or commissioning authority is unavailable."""


def _authority(actor_id, project_id, membership_id=None):
    # Keep the same lock order for issuing and staging.
    actor = get_user_model().objects.select_for_update().filter(pk=actor_id, is_active=True).first()
    project = Project.objects.select_for_update().filter(
        pk=project_id, is_active=True, environment=Project.Environment.TESTING,
    ).first()
    if actor is None or project is None:
        raise TestingCommissioningDenied
    workspace = Account.objects.select_for_update().filter(
        pk=project.account_id, is_active=True,
    ).first()
    if workspace is None:
        raise TestingCommissioningDenied
    members = AccountMembership.objects.select_for_update().filter(
        account_id=workspace.pk, user_id=actor.pk, is_active=True, role__in=ALLOWED_ROLES,
    )
    if membership_id is not None:
        members = members.filter(pk=membership_id)
    membership = members.order_by("pk").first()
    binding = TestingCommissioningBinding.objects.select_for_update().filter(
        project_id=project.pk, revoked_at__isnull=True, expires_at__gt=timezone.now(),
        version__gt=0, policy_version__in=SUPPORTED_POLICY_VERSIONS,
    ).first()
    if membership is None or binding is None or binding.expires_at <= timezone.now():
        raise TestingCommissioningDenied
    return workspace, membership, binding


def _snapshot(workspace, membership, binding):
    return {
        "workspace_id": workspace.pk,
        "actor_id": str(membership.user_id),
        "membership_updated_at": membership.updated_at,
        "membership_role": membership.role,
        "deployment_id": binding.deployment_id,
        "binding_version": binding.version,
        "policy_version": binding.policy_version,
        "contract_version": CONTRACT_VERSION,
    }


@transaction.atomic
def issue_testing_commissioning_intent(authenticated_actor, *, project_id):
    """Internal only; the request may not supply its own workspace or policy."""
    if not authenticated_actor.is_authenticated or authenticated_actor.pk is None:
        raise TestingCommissioningDenied
    workspace, membership, binding = _authority(authenticated_actor.pk, project_id)
    return TestingCommissioningIntent.objects.create(
        binding=binding, membership=membership,
        expires_at=min(timezone.now() + INTENT_TTL, binding.expires_at),
        **_snapshot(workspace, membership, binding),
    )


@transaction.atomic
def stage_testing_commissioning_intent(intent_id):
    """Revalidate one use under locks; stage locally, never publish externally."""
    seed = TestingCommissioningIntent.objects.filter(pk=intent_id).values(
        "actor_id", "binding_id", "membership_id",
    ).first()
    if seed is None:
        raise TestingCommissioningDenied
    workspace, membership, binding = _authority(
        seed["actor_id"], seed["binding_id"], seed["membership_id"]
    )
    intent = TestingCommissioningIntent.objects.select_for_update().filter(pk=intent_id).first()
    now = timezone.now()
    snapshot = _snapshot(workspace, membership, binding)
    if (
        intent is None or intent.staged_at is not None
        or intent.expires_at <= now or binding.expires_at <= now
        or intent.binding_id != binding.pk or intent.membership_id != membership.pk
        or any(getattr(intent, name) != value for name, value in snapshot.items())
    ):
        raise TestingCommissioningDenied
    intent.staged_at = now
    intent.save(update_fields=["staged_at"])
    return TestingCommissioningOutbox.objects.create(intent=intent)


@dataclass(frozen=True, slots=True)
class TestingBindingAttestation:
    """Point-in-time evidence, not a grant or a remotely executable command."""

    intent_id: UUID
    project_id: UUID
    workspace_id: UUID
    deployment_id: UUID
    binding_version: int
    policy_version: int
    contract_version: int
    expires_at: datetime


@transaction.atomic
def read_staged_testing_binding(intent_id, *, expected_deployment_id: UUID):
    """Private Django-side checkpoint; does not publish or renew authority.

    The deployment is selected by the trusted caller's configuration. A
    retry gets the same evidence, only while the original intent and current
    authority still agree. A future publisher still needs revocation and
    durable reconciliation across the two databases.
    """
    seed = (
        TestingCommissioningIntent.objects.filter(pk=intent_id, staged_at__isnull=False)
        .values(
            "actor_id",
            "binding_id",
            "membership_id",
        )
        .first()
    )
    if seed is None:
        raise TestingCommissioningDenied
    workspace, membership, binding = _authority(
        seed["actor_id"],
        seed["binding_id"],
        seed["membership_id"],
    )
    intent = TestingCommissioningIntent.objects.select_for_update().filter(pk=intent_id).first()
    outbox = (
        TestingCommissioningOutbox.objects.select_for_update().filter(intent_id=intent_id).first()
    )
    now = timezone.now()
    snapshot = _snapshot(workspace, membership, binding)
    if (
        intent is None
        or outbox is None
        or binding.deployment_id != expected_deployment_id
        or intent.staged_at is None
        or not intent.created_at <= intent.staged_at <= outbox.created_at <= now
        or not now < intent.expires_at <= min(binding.expires_at, intent.created_at + INTENT_TTL)
        or intent.binding_id != binding.pk
        or intent.membership_id != membership.pk
        or any(getattr(intent, name) != value for name, value in snapshot.items())
    ):
        raise TestingCommissioningDenied
    return TestingBindingAttestation(
        intent_id=intent.pk,
        project_id=binding.project_id,
        workspace_id=workspace.pk,
        deployment_id=binding.deployment_id,
        binding_version=binding.version,
        policy_version=binding.policy_version,
        contract_version=intent.contract_version,
        expires_at=intent.expires_at,
    )
