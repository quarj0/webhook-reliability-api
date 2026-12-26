"""Durable, fail-closed customer hostname provisioning and removal."""

import re
import secrets
from datetime import timedelta

from django.conf import settings
from django.db import IntegrityError, transaction
from django.utils import timezone

from .domain_authority import domain_authority
from .domain_models import PortalDomain, PortalDomainBudget
from .domain_provider import ProviderError, dns_verified, public_subdomain

READY_LEASE = timedelta(minutes=10)
CHECK_INTERVAL = timedelta(minutes=2)
PENDING_WINDOW = timedelta(hours=48)
UNCERTAIN_SETTLE_WINDOW = timedelta(hours=24)
STATE = PortalDomain.State


def configured_target():
    try:
        value = public_subdomain(settings.HOOKSTRIDE_PORTAL_DOMAIN_TARGET, customer=False)
        # The dedicated SaaS target must be a Hookstride-controlled subdomain.
        if value.endswith(".hookstride.com"):
            return value
    except AttributeError, ValueError:
        pass
    return None


def edge_configured():
    return bool(
        re.fullmatch(r"[0-9a-fA-F]{64}", getattr(settings, "HOOKSTRIDE_PORTAL_EDGE_HMAC_KEY", ""))
    )


def domain_ready(row, *, now=None):
    now = now or timezone.now()
    return bool(
        row.workspace_id
        and row.state == STATE.ACTIVE
        and row.ready_until
        and row.ready_until > now
        and row.provider_id
        and row.create_intent_at
        and row.cname_target == configured_target()
        and edge_configured()
        and domain_authority(row.workspace_id, now=now, bound=row)
    )


def managed_hostname(hostname):
    # Unverified pending claims must not deny another merchant an origin.
    # A former *managed* hostname remains reserved against stale origin grants.
    return (
        PortalDomain.objects.filter(hostname=hostname)
        .exclude(
            create_intent_at__isnull=True,
        )
        .exists()
        or PortalDomain.objects.filter(hostname=hostname, state=STATE.RETIRED).exists()
    )


def request_claim(workspace_id, hostname, authority, target):
    now = timezone.now()
    return PortalDomain.objects.create(
        workspace_id=workspace_id,
        hostname=hostname,
        state=STATE.PROOF_REQUIRED,
        cname_target=target,
        dns_challenge=secrets.token_hex(32),
        pending_until=now + PENDING_WINDOW,
        next_check_at=now,
        **authority.fields(),
    )


def mark_deleting(row):
    row.state = STATE.DELETING
    row.ready_until = None
    row.next_check_at = timezone.now()
    row.save(update_fields=["state", "ready_until", "next_check_at"])


def _wait(row, result, *, suspend=False):
    if suspend:
        if row.state == STATE.ACTIVE:
            row.state = STATE.PROVISIONING
            row.pending_until = timezone.now() + PENDING_WINDOW
        row.ready_until = None
    row.last_result = result
    row.next_check_at = timezone.now() + CHECK_INTERVAL
    row.save(
        update_fields=[
            "state",
            "pending_until",
            "ready_until",
            "last_result",
            "next_check_at",
        ]
    )


def _retire(row):
    if row.create_intent_at is None:
        # No external resource was ever attempted and no sessions were issued.
        row.delete()
        return
    # Retain only the hostname tombstone and generation for old-session fencing.
    row.workspace_id = None
    row.state = STATE.RETIRED
    row.authority_kind = ""
    row.authority_id = None
    row.authority_epoch = None
    row.addon_id = None
    row.addon_until = None
    row.dns_challenge = ""
    row.cname_target = ""
    row.pending_until = None
    row.ready_until = None
    row.create_intent_at = None
    row.provider_id = ""
    row.provider_zone = ""
    row.last_result = "removed"
    row.save()


def _eligible(row, now):
    return bool(
        row.workspace_id
        and row.cname_target == configured_target()
        and domain_authority(row.workspace_id, now=now, bound=row)
        and (row.state == STATE.ACTIVE or (row.pending_until and row.pending_until > now))
    )


def _cleanup_locked(row, provider):
    """Remove only the exact owned identity, retaining uncertain intents."""
    if row.create_intent_at is None:
        _retire(row)
        return
    if row.provider_zone != provider.zone_id:
        _wait(row, "provider_zone_mismatch")
        return
    if not row.provider_id:
        recovered = provider.find(row.hostname)
        if recovered is None:
            # A lost POST response can become visible later. Never release this
            # reservation on a single empty read or retry creation blindly.
            _wait(row, "create_unconfirmed")
            return
        # A committed preflight-clear intent in this exclusively managed zone
        # is the only path to recovery from an ambiguous create.
        row.provider_id = recovered.id
        row.save(update_fields=["provider_id"])
        # Commit the recovered provider id before any ambiguous DELETE.
        _wait(row, "removal_pending")
        return
    found = provider.get(row.provider_id, row.hostname)
    if found is not None:
        provider.delete(row.provider_id)
    if provider.get(row.provider_id, row.hostname) or provider.find(row.hostname):
        _wait(row, "removal_pending")
        return
    _retire(row)


def reserve_create(claim_id, provider, cap, proof_check):
    """Commit a single preflight-clear provider reservation before external POST."""
    # Lock order is budget -> hostname row. Other paths never acquire budget
    # while holding a hostname lock.
    with transaction.atomic():
        PortalDomainBudget.objects.select_for_update().get(pk=1)
        row = PortalDomain.objects.select_for_update().filter(pk=claim_id).first()
        if row is None or row.state != STATE.PROOF_REQUIRED or row.create_intent_at is not None:
            return False
        if not _eligible(row, timezone.now()):
            mark_deleting(row)
            return False
        if proof_check(row.hostname, row.dns_challenge, row.cname_target) is not True:
            _wait(row, "dns_pending")
            return False
        # Cloudflare counts pending and active hostnames; uncertain local creates
        # reserve capacity even if their provider listing is not yet visible.
        reserved = PortalDomain.objects.filter(create_intent_at__isnull=False)
        uncertain = reserved.filter(provider_id="").count()
        if reserved.count() >= cap or provider.quota_used() + uncertain >= cap:
            _wait(row, "capacity_wait")
            return False
        if reserved.filter(hostname=row.hostname).exists() or provider.find(row.hostname):
            # Do not adopt or delete a preexisting remote hostname.
            _wait(row, "hostname_unavailable")
            return False
        row.create_intent_at = timezone.now()
        row.provider_zone = provider.zone_id
        row.state = STATE.PROVISIONING
        row.next_check_at = timezone.now() + CHECK_INTERVAL
        row.last_result = "create_unconfirmed"
        try:
            with transaction.atomic():
                row.save(
                    update_fields=[
                        "create_intent_at",
                        "provider_zone",
                        "state",
                        "next_check_at",
                        "last_result",
                    ]
                )
        except IntegrityError:
            # A concurrent reservation cannot cross the partial uniqueness fence.
            return False
        return True


def _submit_create(claim_id, provider, proof_check):
    """Only the worker that just committed a new reservation calls POST once."""
    with transaction.atomic():
        row = PortalDomain.objects.select_for_update().get(pk=claim_id)
        # If preconditions changed before the first call, this invocation knows
        # no provider request has been sent and can safely clear the reservation.
        if (
            row.state != STATE.PROVISIONING
            or row.provider_id
            or not row.create_intent_at
            or row.provider_zone != provider.zone_id
        ):
            return
        if not _eligible(row, timezone.now()) or (
            proof_check(row.hostname, row.dns_challenge, row.cname_target) is not True
        ):
            row.create_intent_at = None
            row.provider_zone = ""
            row.save(update_fields=["create_intent_at", "provider_zone"])
            mark_deleting(row)
            return
        remote = provider.find(row.hostname)
        if remote:
            # A remote identity appeared *before* this worker's first POST.
            # Keep its identity foreign; never adopt or delete it.
            row.create_intent_at = None
            row.provider_zone = ""
            row.save(update_fields=["create_intent_at", "provider_zone"])
            _wait(row, "hostname_unavailable")
            mark_deleting(row)
            return
        remote = provider.create(row.hostname)
        row.provider_id = remote.id
        row.save(update_fields=["provider_id"])
        _wait(row, "certificate_pending")


def _refresh_locked(row, provider, proof_check):
    if row.state == STATE.DELETING:
        _cleanup_locked(row, provider)
        return
    now = timezone.now()
    if not _eligible(row, now):
        mark_deleting(row)
        _cleanup_locked(row, provider)
        return
    proof = proof_check(row.hostname, row.dns_challenge, row.cname_target)
    if row.create_intent_at is None:
        _wait(row, "dns_pending")
        return
    if row.provider_zone != provider.zone_id:
        _wait(row, "provider_zone_mismatch", suspend=True)
        return
    if proof is False:
        # Once a hostname is provisioned, loss of DNS authority retires it.
        mark_deleting(row)
        _cleanup_locked(row, provider)
        return
    if proof is None:
        # DNS outages fail closed but do not immediately delete an owned hostname.
        _wait(row, "dns_unavailable", suspend=True)
        return
    if row.provider_id:
        remote = provider.get(row.provider_id, row.hostname)
        if remote is None:
            # Unexpected external removal is not a reason to recreate a domain.
            mark_deleting(row)
            _cleanup_locked(row, provider)
            return
    else:
        remote = provider.find(row.hostname)
        if remote is None:
            _wait(row, "create_unconfirmed", suspend=True)
            return
        row.provider_id = remote.id
        row.save(update_fields=["provider_id"])
    if not remote.ready:
        _wait(row, "certificate_pending", suspend=True)
        return
    # Recheck actual paid authority after bounded provider round trips.
    now = timezone.now()
    authority = domain_authority(row.workspace_id, now=now, bound=row)
    if not authority:
        mark_deleting(row)
        return
    row.state = STATE.ACTIVE
    row.ready_until = now + READY_LEASE
    row.pending_until = None
    row.addon_until = authority.addon_until
    row.last_result = "active"
    row.next_check_at = now + CHECK_INTERVAL
    row.save(
        update_fields=[
            "state",
            "ready_until",
            "pending_until",
            "addon_until",
            "last_result",
            "next_check_at",
        ]
    )


def reconcile_one(claim_id, provider, cap=100, *, proof_check=dns_verified):
    if not 1 <= cap <= 50000:
        raise ValueError("Portal hostname budget must be between 1 and 50,000.")
    try:
        new = reserve_create(claim_id, provider, cap, proof_check)
        if new:
            _submit_create(claim_id, provider, proof_check)
            return
        with transaction.atomic():
            row = PortalDomain.objects.select_for_update().filter(pk=claim_id).first()
            if row is None or row.state == STATE.RETIRED:
                return
            # A failed reservation (capacity, DNS, remote collision) must keep
            # its specific status; only expiry/revocation changes its lifecycle.
            if row.state == STATE.PROOF_REQUIRED and _eligible(row, timezone.now()):
                return
            _refresh_locked(row, provider, proof_check)
    except ProviderError:
        # Previously committed intent survives rollback. Never log provider
        # payloads or access tokens; readiness expires/fails closed.
        with transaction.atomic():
            row = PortalDomain.objects.select_for_update().filter(pk=claim_id).first()
            if row is not None and row.state != STATE.RETIRED:
                _wait(row, "provider_unavailable", suspend=True)


@transaction.atomic
def confirm_absent(claim_id, provider):
    """Explicit operator recovery for a settled, uncertain create on removal.

    Only permit this after the request could no longer be in flight; the
    operator must verify exclusive-zone records before explicitly running it.
    """
    row = PortalDomain.objects.select_for_update().get(pk=claim_id)
    if (
        row.state != STATE.DELETING
        or row.provider_id
        or not row.create_intent_at
        or row.provider_zone != provider.zone_id
        or row.create_intent_at + UNCERTAIN_SETTLE_WINDOW > timezone.now()
        or provider.find(row.hostname) is not None
    ):
        raise ValueError("The uncertain hostname is not eligible for confirmed-absent removal.")
    _retire(row)
