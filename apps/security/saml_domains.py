"""Verified exact-domain SAML discovery; DNS proof is not user identity proof."""

import secrets
from datetime import timedelta

import dns.exception
import dns.name
import dns.resolver
import idna
import tldextract
from django.db import IntegrityError, transaction
from django.utils import timezone
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import serializers
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response
from rest_framework.throttling import UserRateThrottle

from apps.controlplane.base import ControlPlaneAuthenticatedView
from apps.controlplane.models import WorkspaceAuditEvent
from apps.security.models import WorkspaceSAMLConfiguration, WorkspaceSAMLDomain
from apps.security.saml_configuration import _authorize
from apps.security.saml_entitlement import saml_contract
from apps.security.saml_login import (
    SAMLPublicView,
    _locked_first,
    _redirect,
    _valid_config,
    saml_origins,
    start_saml,
)

PROOF_TTL = timedelta(hours=24)
VERIFIED_TTL = timedelta(days=30)
LABEL = "_hookstride-sso."
TOKEN_PREFIX = "hookstride-sso="
PSL = tldextract.TLDExtract(
    cache_dir=None,
    suffix_list_urls=(),
    include_psl_private_domains=True,
)


def normalized_domain(value):
    if not isinstance(value, str) or not 1 <= len(value) <= 253:
        raise ValueError("Invalid domain")
    if value != value.strip() or value.endswith(".") or any(char in value for char in "@/\\:*?#[]"):
        raise ValueError("Invalid domain")
    try:
        domain = idna.encode(value, uts46=True, std3_rules=True).decode("ascii").lower()
    except idna.IDNAError as exc:
        raise ValueError("Invalid domain") from exc
    labels = domain.split(".")
    if len(labels) < 2 or any(
        not label or any(char not in "abcdefghijklmnopqrstuvwxyz0123456789-" for char in label)
        for label in labels
    ):
        raise ValueError("Invalid domain")
    # Exact hostname only; private and ICANN public suffixes never qualify.
    extracted = PSL(domain)
    if not extracted.domain or not extracted.suffix:
        raise ValueError("Invalid domain")
    if len(LABEL + domain) > 253:
        raise ValueError("Invalid domain")
    return domain


def _proof_present(domain, token):
    """Use only the deployment's configured recursive DNS resolver; no HTTP."""
    expected = (TOKEN_PREFIX + token).encode("ascii")
    qname = dns.name.from_text(LABEL + domain + ".")
    try:
        answer = dns.resolver.Resolver().resolve(qname, "TXT", search=False, lifetime=3)
        # Don't accept validation delegated through a CNAME to another hostname.
        if answer.canonical_name != qname or answer.rrset.name != qname:
            return False
        return any(secrets.compare_digest(b"".join(record.strings), expected) for record in answer)
    except dns.exception.DNSException, OSError, AttributeError:
        return False


def current_claim(claim, now):
    config = claim.configuration
    return (
        claim.verified_at is not None
        and claim.verified_until is not None
        and claim.verified_until > now
        and claim.configuration_revision == config.revision
        and _valid_config(config, now)
    )


def _summary(config, claim):
    now = timezone.now()
    if claim is None:
        return {
            "domain": "",
            "status": "unconfigured",
            "txt_name": "",
            "txt_value": "",
            "proof_expires_at": None,
            "verified_until": None,
        }
    valid = current_claim(claim, now)
    pending = (
        bool(claim.proof)
        and claim.proof_expires_at > now
        and claim.configuration_revision == config.revision
        and _valid_config(config, now)
    )
    return {
        "domain": claim.domain,
        "status": (
            "renewing"
            if valid and pending
            else "verified"
            if valid
            else "pending"
            if pending
            else "expired"
        ),
        "txt_name": LABEL + claim.domain if pending else "",
        "txt_value": TOKEN_PREFIX + claim.proof if pending else "",
        "proof_expires_at": claim.proof_expires_at if pending else None,
        "verified_until": claim.verified_until if valid else None,
    }


class DomainInput(serializers.Serializer):
    domain = serializers.CharField(max_length=253, trim_whitespace=False)


class ClaimSummary(serializers.Serializer):
    domain = serializers.CharField(allow_blank=True)
    status = serializers.ChoiceField(
        choices=["unconfigured", "pending", "verified", "renewing", "expired"]
    )
    txt_name = serializers.CharField(allow_blank=True)
    txt_value = serializers.CharField(allow_blank=True)
    proof_expires_at = serializers.DateTimeField(allow_null=True)
    verified_until = serializers.DateTimeField(allow_null=True)


class DomainOwnerRateThrottle(UserRateThrottle):
    scope = "saml_domain_owner"
    rate = "20/min"


def _owner_response(config, claim):
    return Response(
        ClaimSummary(_summary(config, claim)).data, headers={"Cache-Control": "private, no-store"}
    )


def _audit(config, request, action):
    WorkspaceAuditEvent.objects.create(
        account_id=config.account_id,
        actor=request.user,
        action=action,
        metadata={},
    )


class WorkspaceSAMLDomainView(ControlPlaneAuthenticatedView):
    throttle_classes = [DomainOwnerRateThrottle]

    @extend_schema(responses=ClaimSummary)
    def get(self, request, account_id):
        config = _authorize(request, account_id)
        return _owner_response(
            config, WorkspaceSAMLDomain.objects.filter(configuration=config).first()
        )

    @extend_schema(request=DomainInput, responses=ClaimSummary)
    @transaction.atomic
    def put(self, request, account_id):
        config = _authorize(request, account_id, lock=True)
        if not _valid_config(config, timezone.now()):
            raise ValidationError("Configure a currently available identity provider first.")
        if not isinstance(request.data, dict) or set(request.data) != {"domain"}:
            raise ValidationError("Provide exactly one company email domain.")
        form = DomainInput(data=request.data)
        form.is_valid(raise_exception=True)
        try:
            domain = normalized_domain(form.validated_data["domain"])
        except ValueError:
            raise ValidationError("Provide a valid company email domain.") from None
        now = timezone.now()
        old = WorkspaceSAMLDomain.objects.select_for_update().filter(configuration=config).first()
        # A fresh challenge for the same canonical domain and current exact trust
        # leaves the existing expiry intact. A different domain never keeps old proof.
        preserve = bool(old and old.domain == domain and current_claim(old, now))
        claim, _ = WorkspaceSAMLDomain.objects.update_or_create(
            configuration=config,
            defaults={
                "domain": domain,
                "configuration_revision": config.revision,
                "proof": secrets.token_urlsafe(32),
                "proof_expires_at": now + PROOF_TTL,
                "verified_at": old.verified_at if preserve else None,
                "verified_until": old.verified_until if preserve else None,
            },
        )
        _audit(config, request, "saml.domain.proof_requested")
        return _owner_response(config, claim)

    @extend_schema(request=None, responses=ClaimSummary)
    def post(self, request, account_id):
        # DNS resolution occurs outside the transaction, after initial strong authorization.
        config = _authorize(request, account_id)
        claim = WorkspaceSAMLDomain.objects.filter(configuration=config).first()
        if (
            request.data
            or not claim
            or _summary(config, claim)["status"] not in {"pending", "renewing"}
        ):
            raise ValidationError("Request a current domain proof first.")
        if not _proof_present(claim.domain, claim.proof):
            raise ValidationError("Domain proof could not be verified.")
        return self._complete(request, account_id, claim.pk, claim.proof)

    @transaction.atomic
    def _complete(self, request, account_id, claim_id, proof):
        config = _authorize(request, account_id, lock=True)
        claim = (
            WorkspaceSAMLDomain.objects.select_for_update()
            .filter(
                pk=claim_id,
                configuration=config,
                proof=proof,
            )
            .first()
        )
        now = timezone.now()
        if not claim or _summary(config, claim)["status"] not in {"pending", "renewing"}:
            raise ValidationError("Domain proof is no longer current.")
        # Expired claims may be replaced, never an active current claim. The partial
        # unique constraint is also the race fence when two owners verify concurrently.
        WorkspaceSAMLDomain.objects.filter(
            domain=claim.domain,
            verified_until__lte=now,
        ).exclude(pk=claim.pk).update(verified_at=None, verified_until=None)
        try:
            with transaction.atomic():
                claim.verified_at = now
                contract = saml_contract(config, now=now)
                if not contract:
                    raise ValidationError("Domain proof is no longer current.")
                claim.verified_until = min(
                    now + VERIFIED_TTL, contract.valid_until, config.certificate_expires_at
                )
                # Consume this exact challenge; it cannot be replayed to extend the lease.
                claim.proof = ""
                claim.save(update_fields=["verified_at", "verified_until", "proof"])
        except IntegrityError:
            raise ValidationError("Domain proof could not be verified.") from None
        _audit(config, request, "saml.domain.verified")
        return _owner_response(config, claim)

    @extend_schema(request=None, responses=ClaimSummary)
    @transaction.atomic
    def delete(self, request, account_id):
        config = _authorize(request, account_id, lock=True)
        WorkspaceSAMLDomain.objects.filter(configuration=config).delete()
        _audit(config, request, "saml.domain.revoked")
        return _owner_response(config, None)


class SAMLDomainDiscoveryView(SAMLPublicView):
    @extend_schema(parameters=[OpenApiParameter("domain", str)], responses={302: None})
    @transaction.atomic
    def get(self, request):
        _, frontend = saml_origins()
        denied = frontend + "/login/saml?unavailable=1"
        query = request.query_params
        if set(query) != {"domain"} or len(query.getlist("domain")) != 1:
            return _redirect(denied)
        try:
            domain = normalized_domain(query["domain"])
        except ValueError:
            return _redirect(denied)
        # Resolve the exact verified claim; fail closed if the joined trust
        # rows are being changed rather than waiting in reverse lock order.
        candidate = (
            WorkspaceSAMLDomain.objects.filter(
                domain=domain,
                verified_until__gt=timezone.now(),
            )
            .values_list("configuration_id", flat=True)
            .first()
        )
        if not candidate:
            return _redirect(denied)
        try:
            config = _locked_first(
                WorkspaceSAMLConfiguration.objects.select_related("account").filter(
                    pk=candidate,
                )
            )
        except ValidationError:
            return _redirect(denied)
        if not config:
            return _redirect(denied)
        claim = WorkspaceSAMLDomain.objects.filter(
            configuration=config,
            domain=domain,
        ).first()
        if not claim or not current_claim(claim, timezone.now()):
            return _redirect(denied)
        try:
            return start_saml(config, timezone.now())
        except ValidationError:
            return _redirect(denied)
