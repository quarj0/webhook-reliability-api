"""Unwired, exact portal owner scope and durable provider reservation.

Only future approved control-plane routes may invoke these operations. No
current URL, Worker, task, hosted link, Cloudflare write or key loader calls
this module. Provider readiness is not enabled by any new feature flag.
"""

import hashlib
import secrets
from datetime import timedelta

from django.db import IntegrityError, transaction
from django.http import Http404
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework.exceptions import PermissionDenied, ValidationError

from apps.controlplane.access import get_project_membership, require_role
from apps.controlplane.models import AccountMembership

from . import portal
from .models import PortalBrand, PortalDomainConnectAttempt, PortalHostedDomainClaim
from .portal_provider_contract import (
    hosted_evidence_current,
    signed_ownership_apply_url,
    verify_discovery,
)

CALLBACK_TTL = timedelta(minutes=10)


def _owner_brand(request, project_id, *, lock=False):
    project = portal.authorize(request, project_id, lock=lock)
    _, member = get_project_membership(request.user, project.pk)
    require_role(member, AccountMembership.Role.OWNER)
    if not portal.domain_access(project.account_id, portal.plan(project.account_id)):
        raise PermissionDenied()
    brands = PortalBrand.objects.all()
    if lock:
        brands = brands.select_for_update()
    brand = get_object_or_404(brands, workspace_id=project.account_id)
    if not brand.hostname:
        raise ValidationError("Save a custom domain first.")
    return project, brand


def _unchanged(prior, current):
    return (
        prior.pk == current.pk
        and prior.workspace_id == current.workspace_id
        and prior.hostname == current.hostname
        and prior.challenge == current.challenge
    )


def _ownership_fresh(brand, now):
    return brand.verified_until is not None and brand.verified_until > now


def _require_fresh_dns(brand):
    # Independent exact saved TXT observation, not a callback/provider response.
    if not portal.verified(brand.hostname, brand.challenge):
        raise ValidationError("DNS ownership could not be independently verified.")


def _matches_claim(claim, brand, contract):
    return (
        claim.workspace_id == brand.workspace_id
        and claim.hostname == brand.hostname
        and claim.challenge == brand.challenge
        and claim.provider_revision == contract.revision
        and claim.zone_id == contract.zone_id
        and claim.cname_target == contract.cname_target
    )


def reserve_hosted_claim(request, project_id, contract):
    """Reserve an exact hostname atomically. No provider POST is made.

    The operator contract is a future authenticated commissioning input. A
    host reservation is never silently released after domain change, downgrade
    or account erasure; provider cleanup and route fencing need separate proof.
    """
    if request.method != "POST":
        raise Http404
    project, prior = _owner_brand(request, project_id)
    contract.customer_hostname(prior.hostname)
    if not _ownership_fresh(prior, timezone.now()):
        raise ValidationError("Verify domain ownership first.")
    _require_fresh_dns(prior)
    try:
        with transaction.atomic():
            current_project, brand = _owner_brand(request, project_id, lock=True)
            if (
                current_project.account_id != project.account_id
                or not _unchanged(prior, brand)
                or not _ownership_fresh(brand, timezone.now())
            ):
                raise ValidationError("Domain changed. Refresh and retry.")
            claim = (
                PortalHostedDomainClaim.objects.select_for_update()
                .filter(
                    workspace_id=brand.workspace_id,
                )
                .first()
            )
            if claim:
                if not _matches_claim(claim, brand, contract):
                    raise ValidationError("Existing hosted domain requires reviewed cleanup.")
                return claim
            return PortalHostedDomainClaim.objects.create(
                workspace_id=brand.workspace_id,
                hostname=brand.hostname,
                challenge=brand.challenge,
                provider_revision=contract.revision,
                zone_id=contract.zone_id,
                cname_target=contract.cname_target,
            )
    except IntegrityError:
        # Unique hostname and workspace fences cover simultaneous cross-tenant
        # claims. Never disclose any existing foreign reservation.
        raise ValidationError("Hosted domain reservation unavailable.") from None


def check_hosted_claim(request, project_id, contract, *, snapshot, observation):
    """Read-only readiness decision; not a persisted or publicly exposed flag."""
    _, prior = _owner_brand(request, project_id)
    if not _ownership_fresh(prior, timezone.now()) or not portal.verified(
        prior.hostname, prior.challenge
    ):
        return False
    with transaction.atomic():
        _, brand = _owner_brand(request, project_id, lock=True)
        if not _unchanged(prior, brand):
            return False
        claim = (
            PortalHostedDomainClaim.objects.select_for_update()
            .filter(
                workspace_id=brand.workspace_id,
            )
            .first()
        )
        now = timezone.now()
        return bool(
            claim
            and claim.provider_hostname_id
            and _matches_claim(claim, brand, contract)
            and _ownership_fresh(brand, now)
            and hosted_evidence_current(
                contract=contract,
                snapshot=snapshot,
                observation=observation,
                hostname=brand.hostname,
                provider_id=claim.provider_hostname_id,
                workspace=brand.workspace_id,
                revision=claim.revision,
                now=now,
            )
        )


def _nonce_digest(nonce):
    return hashlib.sha256(nonce.encode("ascii")).hexdigest()


def _valid_nonce(nonce):
    return (
        isinstance(nonce, str)
        and len(nonce) == 43
        and all(
            char in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-"
            for char in nonce
        )
    )


def prepare_domain_connect(
    request,
    project_id,
    contract,
    *,
    zone,
    discovery_txt,
    provider_settings,
    template_version,
    signer,
):
    """Stage bound nonce and signed URL; actual provider consent still required.

    Discovery data must originate from the future restricted, approved provider
    client, not from a public view or customer's input. No HTTP call here.
    """
    if request.method != "POST":
        raise Http404
    project, prior = _owner_brand(request, project_id)
    verify_discovery(
        contract,
        hostname=prior.hostname,
        zone=zone,
        discovery_txt=discovery_txt,
        settings=provider_settings,
        template_version=template_version,
    )
    with transaction.atomic():
        current_project, brand = _owner_brand(request, project_id, lock=True)
        if current_project.account_id != project.account_id or not _unchanged(prior, brand):
            raise ValidationError("Domain changed. Refresh and retry.")
        now = timezone.now()
        nonce = secrets.token_urlsafe(32)
        expires = min(now + CALLBACK_TTL, request.auth.expires_at)
        if expires <= now:
            raise PermissionDenied()
        url = signed_ownership_apply_url(
            contract,
            hostname=brand.hostname,
            zone=zone,
            challenge=brand.challenge,
            nonce=nonce,
            signer=signer,
        )
        PortalDomainConnectAttempt.objects.update_or_create(
            workspace_id=brand.workspace_id,
            defaults={
                "project": current_project,
                "issuer_id": request.auth.pk,
                "hostname": brand.hostname,
                "challenge": brand.challenge,
                "provider_revision": contract.revision,
                "nonce_digest": _nonce_digest(nonce),
                "expires_at": expires,
                "consumed_at": None,
            },
        )
    return url


def _attempt(project, brand, request, contract, nonce, *, lock=False):
    if not _valid_nonce(nonce):
        raise Http404
    attempts = PortalDomainConnectAttempt.objects.all()
    if lock:
        attempts = attempts.select_for_update()
    return get_object_or_404(
        attempts,
        workspace_id=brand.workspace_id,
        project_id=project.pk,
        issuer_id=request.auth.pk,
        hostname=brand.hostname,
        challenge=brand.challenge,
        provider_revision=contract.revision,
        nonce_digest=_nonce_digest(nonce),
        consumed_at__isnull=True,
        expires_at__gt=timezone.now(),
    )


def verify_domain_connect_return(request, project_id, contract, *, nonce):
    """The future callback GET is inert; only authenticated POST calls this.

    Provider success/callback parameters are *not* evidence. Current DNS is
    independently checked, then exact session, owner, paid entitlement,
    project, saved challenge, nonce and expiry are re-read under locks.
    """
    if request.method != "POST":
        raise Http404
    project, prior = _owner_brand(request, project_id)
    _attempt(project, prior, request, contract, nonce)
    _require_fresh_dns(prior)
    with transaction.atomic():
        current_project, brand = _owner_brand(request, project_id, lock=True)
        if current_project.account_id != project.account_id or not _unchanged(prior, brand):
            raise ValidationError("Domain changed. Refresh and retry.")
        attempt = _attempt(current_project, brand, request, contract, nonce, lock=True)
        now = timezone.now()
        if attempt.expires_at <= now:
            raise Http404
        brand.verified_until = now + portal.VERIFICATION_TTL
        brand.save(update_fields=["verified_until"])
        attempt.consumed_at = now
        attempt.save(update_fields=["consumed_at"])
        return brand.verified_until
