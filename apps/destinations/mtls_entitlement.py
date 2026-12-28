"""Live workspace-plan authority, separate from per-project TLS configuration."""

from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import UUID

from django.db import DatabaseError, connection, transaction
from django.db.models import Q
from django.utils import timezone

from apps.billing.enterprise_contracts import contract_for_enterprise_feature
from apps.billing.paid_security import (
    PAID_SECURITY_FEATURE_PLANS,
    paid_security_deadline,
    paid_security_subscriptions,
)
from apps.webhooks.models import Project

MTLS_PAID_PLANS = PAID_SECURITY_FEATURE_PLANS["mtls"]


@dataclass(frozen=True)
class PaidMTLSAuthority:
    workspace_id: UUID
    subscription_id: UUID
    epoch: UUID
    valid_until: datetime


@dataclass(frozen=True)
class VersionedPaidMTLSAuthority:
    workspace_id: UUID
    purchase_id: UUID
    activation_digest: str
    valid_until: datetime


def _versioned_mtls_authorities(project, now):
    """Return None only when there is no activated versioned workspace history.

    Exact same-DB paid target and current roster evidence is mandatory once
    versioned history exists.
    This permits credential preparation only; independent delivery/listener role
    publication still requires the exact committed delivery handoff generation.
    Current source/target mismatch, an unavailable reader or a conflicting
    legacy grant is denial, never permission to return legacy paid authority.
    """
    from apps.billing.models import CustomWorkspacePeriod, EventPlanFreePeriod, EventPlanPurchase

    if not (
        EventPlanPurchase.objects.filter(
            workspace_id=project.account_id, activated_at__isnull=False,
        ).exists()
        or EventPlanFreePeriod.objects.filter(workspace_id=project.account_id).exists()
        or CustomWorkspacePeriod.objects.filter(
            workspace_id=project.account_id, starts_at__isnull=False,
        ).exists()
    ):
        return None
    if connection.vendor != "postgresql":
        return ()
    params = {"workspace": project.account_id, "project": project.pk, "now": now}
    try:
        with transaction.atomic(), connection.cursor() as cursor:
            cursor.execute(
                "SELECT to_regprocedure("
                "'hookstride_data.versioned_mtls_source_paid_authorities(uuid,uuid)')"
            )
            if cursor.fetchone()[0] is not None:
                cursor.execute(
                    "SELECT authority_kind,authority_id,authority_binding "
                    "FROM hookstride_data.versioned_mtls_source_paid_authorities(%s,%s)",
                    (project.pk, project.account_id),
                )
                candidates = cursor.fetchall()
                if not 1 <= len(candidates) <= 64:
                    return ()
                resolved = []
                for kind, identity, binding in candidates:
                    if kind == "custom":
                        current = contract_for_enterprise_feature(
                            project.account_id, "mtls", now=now,
                        )
                        if len(candidates) != 1 or not current or str(current.pk) != binding:
                            return ()
                        return (current,)
                    if kind == "paid_purchase":
                        purchase = EventPlanPurchase.objects.filter(
                            pk=identity, workspace_id=project.account_id,
                            activated_at__lte=now, activation_digest=binding,
                            plan_code__in=("flex", "team"), revoked_at__isnull=True,
                            seal_requested_at__isnull=True, activation_review_at__isnull=True,
                        ).filter(
                            Q(period_ends_at__isnull=True) | Q(period_ends_at__gt=now),
                        ).first()
                        if not purchase:
                            return ()
                        deadline = purchase.period_ends_at or datetime.max.replace(tzinfo=UTC)
                        resolved.append((
                            0 if purchase.plan_code == "team" else 1,
                            VersionedPaidMTLSAuthority(
                                project.account_id, purchase.pk, binding, deadline,
                            ),
                        ))
                    elif kind == "legacy_flex":
                        subscription, separator, epoch = binding.partition(":")
                        if not separator:
                            return ()
                        legacy = paid_security_subscriptions(
                            project.account_id, MTLS_PAID_PLANS, now=now,
                            subscription_id=subscription,
                        ).first()
                        if not legacy or str(legacy.security_entitlement_epoch) != epoch:
                            return ()
                        deadline = paid_security_deadline(legacy, now=now)
                        if deadline is None:
                            return ()
                        resolved.append((2, PaidMTLSAuthority(
                            project.account_id, legacy.pk,
                            legacy.security_entitlement_epoch, deadline,
                        )))
                    else:
                        return ()
                return tuple(
                    authority for _, authority in sorted(resolved, key=lambda item: item[0])
                )
            # Historical owner-only rehearsal path before this narrow function
            # is installed. Never let a normal source role fall back to target
            # table reads after the reviewed authority interface is absent.
            cursor.execute(
                "SELECT current_setting('role',true)='none' AND "
                "session_user::regrole::oid=nspowner FROM pg_namespace "
                "WHERE nspname='hookstride_data'"
            )
            owner = cursor.fetchone()
            if not owner or owner[0] is not True:
                return ()
            cursor.execute(
                """SELECT EXISTS(
                     SELECT FROM hookstride_data.workspace_intake_grants
                     WHERE workspace_id=%(workspace)s AND sealed_at IS NULL)""",
                params,
            )
            if cursor.fetchone()[0]:
                return ()
            cursor.execute(
                """SELECT g.contract_id,least(g.authority_until,g.ends_at,c.valid_until)
                   FROM hookstride_data.custom_period_grants g
                   JOIN hookstride_data.workspace_escrow_authority a
                     ON a.singleton AND a.id=g.target_id
                   JOIN hookstride_data.custom_period_current_projects roster
                     ON roster.period_id=g.period_id AND roster.workspace_id=g.workspace_id
                     AND roster.project_id=%(project)s
                   JOIN hookstride_data.projects p ON p.id=%(project)s AND p.active
                     AND p.environment='production'
                     AND p.versioned_billing_target_id=g.target_id
                     AND p.config_expires_at>clock_timestamp()
                   JOIN public.webhooks_project source ON source.id=p.id
                     AND source.account_id=%(workspace)s AND source.environment='production'
                     AND source.is_active
                   JOIN hookstride_data.workspace_intake_projects b ON b.project_id=p.id
                     AND b.workspace_id=source.account_id
                   JOIN public.billing_workspaceenterprisecontract c
                     ON c.id=g.contract_id AND c.workspace_id=g.workspace_id
                   WHERE g.workspace_id=%(workspace)s AND g.sealed_at IS NULL
                     AND g.published_at=g.starts_at
                     AND g.starts_at<=%(now)s AND g.ends_at>%(now)s
                     AND g.authority_until>clock_timestamp()
                     AND c.status='approved' AND c.approved_at<=%(now)s
                     AND c.valid_from<=%(now)s AND c.valid_until>%(now)s
                     AND hookstride_data.custom_scope_paid_source(
                       g.period_id,g.workspace_id,g.target_id,g.runtime_manifest_digest)
                     AND (SELECT array_agg(cp.project_id ORDER BY cp.project_id)
                          FROM hookstride_data.custom_period_current_projects cp
                          WHERE cp.period_id=g.period_id AND cp.workspace_id=g.workspace_id)
                         =hookstride_data.custom_exact_active_roster(g.workspace_id,g.period_id)
                   FOR SHARE OF g,c,p,roster,a,source,b NOWAIT""",
                params,
            )
            custom = cursor.fetchall()
            cursor.execute(
                """SELECT l.purchase_id,l.activation_digest,r.subscription_id,
                          l.period_ends_at
                   FROM hookstride_data.event_plan_meter_lots l
                   JOIN hookstride_data.workspace_escrow_authority a
                     ON a.singleton AND a.id=l.target_id
                   JOIN hookstride_data.event_plan_meter_current_projects roster
                     ON roster.lot_id=l.lot_id AND roster.workspace_id=l.workspace_id
                     AND roster.project_id=%(project)s
                   JOIN hookstride_data.projects p ON p.id=%(project)s AND p.active
                     AND p.environment='production'
                     AND p.versioned_billing_target_id=l.target_id
                     AND p.config_expires_at>clock_timestamp()
                   JOIN public.webhooks_project source ON source.id=p.id
                     AND source.account_id=%(workspace)s AND source.environment='production'
                     AND source.is_active
                   JOIN hookstride_data.workspace_intake_projects b ON b.project_id=p.id
                     AND b.workspace_id=source.account_id
                   LEFT JOIN public.billing_eventplanlegacyreservation r
                     ON r.id=l.source_reservation_id AND r.workspace_id=l.workspace_id
                   WHERE l.workspace_id=%(workspace)s AND l.kind IN ('team','flex')
                     AND l.sealed_at IS NULL AND l.published_at=l.activated_at
                     AND l.activated_at<=%(now)s AND l.authority_until>clock_timestamp()
                     AND (l.period_ends_at IS NULL OR l.period_ends_at>%(now)s)
                     AND hookstride_data.event_plan_meter_source_matches(l)
                     AND hookstride_data.event_plan_meter_current_scope_matches(
                       l.lot_id,l.workspace_id,l.target_id)
                   ORDER BY (l.kind='team') DESC,l.lot_id LIMIT 65
                   FOR SHARE OF l,p,roster,a,source,b NOWAIT""",
                params,
            )
            paid = cursor.fetchall()
            if len(custom)>1 or len(paid)>64 or (custom and paid):
                return ()
            if custom:
                contract, _deadline = custom[0]
                current = contract_for_enterprise_feature(project.account_id, "mtls", now=now)
                return (current,) if current and current.pk == contract else ()
            resolved = []
            for purchase_id, digest, subscription_id, deadline in paid:
                deadline = deadline or datetime.max.replace(tzinfo=UTC)
                if purchase_id and not subscription_id:
                    resolved.append(VersionedPaidMTLSAuthority(project.account_id,purchase_id,digest,deadline))
                elif subscription_id and not purchase_id:
                    legacy = paid_security_subscriptions(
                        project.account_id,MTLS_PAID_PLANS,now=now,subscription_id=subscription_id,
                    ).first()
                    if not legacy:
                        return ()
                    deadline = min(deadline,paid_security_deadline(legacy,now=now))
                    resolved.append(PaidMTLSAuthority(
                        project.account_id,legacy.pk,legacy.security_entitlement_epoch,deadline,
                    ))
                else:
                    return ()
            return tuple(resolved)
    except DatabaseError:
        return ()


def mtls_authorities(project, *, now=None):
    """Return current canonical grants, not operator or runtime enrollment flags."""
    now = now or timezone.now()
    if (
        not project.is_active
        or project.environment != Project.Environment.PRODUCTION
        or not Project.objects.filter(
            pk=project.pk,
            account_id=project.account_id,
            environment=Project.Environment.PRODUCTION,
            is_active=True,
            account__is_active=True,
        ).exists()
    ):
        return ()
    versioned = _versioned_mtls_authorities(project, now)
    if versioned is not None:
        return versioned
    enterprise = contract_for_enterprise_feature(project.account_id, "mtls", now=now)
    paid = (
        PaidMTLSAuthority(project.account_id, row.pk, row.security_entitlement_epoch, deadline)
        for row in paid_security_subscriptions(project.account_id, MTLS_PAID_PLANS, now=now)
        if (deadline := paid_security_deadline(row, now=now)) is not None
    )
    return (*((enterprise,) if enterprise else ()), *paid)


def binding_fields(authority):
    if isinstance(authority, VersionedPaidMTLSAuthority):
        return {
            "enterprise_contract_id": None,
            "paid_subscription_id": None,
            "paid_security_epoch": None,
            "versioned_purchase_id": authority.purchase_id,
            "versioned_activation_digest": authority.activation_digest,
        }
    if isinstance(authority, PaidMTLSAuthority):
        return {
            "enterprise_contract_id": None,
            "paid_subscription_id": authority.subscription_id,
            "paid_security_epoch": authority.epoch,
            "versioned_purchase_id": None,
            "versioned_activation_digest": None,
        }
    return {
        "enterprise_contract_id": authority.pk,
        "paid_subscription_id": None,
        "paid_security_epoch": None,
        "versioned_purchase_id": None,
        "versioned_activation_digest": None,
    }


def bound_to_authority(credential, authority):
    return all(
        getattr(credential, name) == value for name, value in binding_fields(authority).items()
    )


def authority_filter(authorities):
    predicate = Q(pk__in=[])
    for authority in authorities:
        predicate |= Q(**binding_fields(authority))
    return predicate


def mtls_contract(project, *, now=None, credential=None, authorities=None):
    """Select an existing binding exactly, or a canonical authority for new issuance.

    A second purchase or a replacement contract cannot silently resurrect a
    credential tied to a previous plan epoch, nor invalidate an independently
    current binding merely by taking priority for new credentials.
    """
    if authorities is None:
        authorities = mtls_authorities(project, now=now)
    eligible = (a for a in authorities if a.workspace_id == project.account_id)
    if credential is not None:
        return next((a for a in eligible if bound_to_authority(credential, a)), None)
    return next(eligible, None)
