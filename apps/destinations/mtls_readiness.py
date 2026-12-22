"""Bounded, exact source-scope proof of data-plane publication, not network health."""

from django.utils import timezone

from apps.destinations.models import ProjectMTLSEntitlement


def authority_deadline(project, contract, *, direction, now=None):
    """Historical grants or a previous contract/handoff cannot advertise readiness."""
    now = now or timezone.now()
    if not contract or not project.django_admission_epoch:
        return None
    if direction not in {"inbound", "outbound"}:
        raise ValueError("Unknown mTLS authority direction.")
    field = f"{direction}_verified_until"
    expires = ProjectMTLSEntitlement.objects.filter(
        project_id=project.pk,
        account_id=project.account_id,
        environment=project.environment,
        verified_contract_id=contract.pk,
        verified_handoff_epoch=project.django_admission_epoch,
        expires_at__gt=now,
        revoked_at__isnull=True,
        **{f"{field}__gt": now},
    ).values_list(field, flat=True).first()
    return min(expires, contract.valid_until) if expires else None


def listener_readback(project, contract, *, now=None):
    """Actual dedicated listener presence, not Internet reachability or a TLS delivery receipt."""
    now = now or timezone.now()
    authority = authority_deadline(project, contract, direction="inbound", now=now)
    if not authority:
        return None, None
    receipt = ProjectMTLSEntitlement.objects.filter(
        project_id=project.pk, account_id=project.account_id, environment=project.environment,
        verified_contract_id=contract.pk, verified_handoff_epoch=project.django_admission_epoch,
        expires_at__gt=now, revoked_at__isnull=True, listener_verified_until__gt=now,
    ).exclude(listener_hostname="").values_list(
        "listener_hostname", "listener_verified_until",
    ).first()
    return (receipt[0], min(authority, receipt[1])) if receipt else (None, None)
