"""Owner-only verification of an existing Paystack test transaction.

No new charge, refund, subscription, entitlement or policy is created here.
Only bounded synthetic/test provider metadata is retained, never provider PII.
"""

import hashlib
import json
import re
from datetime import UTC, timedelta
from urllib.parse import quote

import httpx
from django.conf import settings
from django.db import DatabaseError, connection, transaction
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from apps.billing.models import VersionedPaymentSandboxEvidence
from apps.billing.pricing_preview_api import pricing_catalog_revision
from apps.billing.renewal import checkout_integration_identity

HEX = re.compile(r"[a-f0-9]{64}\Z")
REFERENCE = re.compile(r"[A-Za-z0-9_.=-]{12,100}\Z")


def current_gateway_domain():
    key=settings.PAYSTACK_SECRET_KEY
    if isinstance(key,str):
        for domain in ("test","live"):
            if key.startswith(f"sk_{domain}_") and len(key)>16:
                return domain
    return ""


def _sha(value):
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _evidence_digest(fields):
    data={name:fields[name] for name in (
        "catalog_revision","runtime_manifest_digest","integration_identity","reference_digest",
        "transaction_digest","amount_minor","currency","provider_domain",
    )}
    data["provider_paid_at"]=fields["provider_paid_at"].astimezone(UTC).isoformat()
    data["verified_at"]=fields["verified_at"].astimezone(UTC).isoformat()
    return _sha(json.dumps(data,sort_keys=True,separators=(",",":")))


def _fetch_test_payment(reference):
    if current_gateway_domain()!="test" or not REFERENCE.fullmatch(reference):
        raise ValueError("Only an exact test-mode reference may be verified.")
    with httpx.Client(
        timeout=httpx.Timeout(12.0,connect=3.0),follow_redirects=False,trust_env=False,
    ) as client, client.stream(
        "GET","https://api.paystack.co/transaction/verify/"+quote(reference,safe=""),
        headers={"Authorization":"Bearer "+settings.PAYSTACK_SECRET_KEY,
                 "Accept":"application/json"},
    ) as response:
        if response.status_code!=200:
            raise ValueError("Test payment verification unavailable.")
        raw=bytearray()
        for chunk in response.iter_bytes():
            if len(raw)+len(chunk)>262144:
                raise ValueError("Test payment verification unavailable.")
            raw.extend(chunk)
    resolved=json.loads(raw)
    if not isinstance(resolved,dict) or resolved.get("status") is not True:
        raise ValueError("Test payment verification unavailable.")
    return resolved.get("data")


def verify_existing_sandbox_payment(reference,expected_amount_minor,manifest):
    """Read-only provider verification under the explicit owner command."""
    if (
        connection.vendor!="postgresql" or connection.in_atomic_block
        or current_gateway_domain()!="test" or not isinstance(reference,str)
        or not REFERENCE.fullmatch(reference) or type(expected_amount_minor) is not int
        or not 100<=expected_amount_minor<=2**31-1
        or not isinstance(manifest,str) or not HEX.fullmatch(manifest)
    ):
        raise ValueError("Exact test-mode payment verification required.")
    from apps.billing.runtime_preflight import _physical_target

    try:
        with transaction.atomic(),connection.cursor() as cursor:
            if _physical_target(cursor,manifest,None) is None:
                raise ValueError("Exact commissioned target unavailable.")
        integration=checkout_integration_identity()
        revision=pricing_catalog_revision()
        if not HEX.fullmatch(integration) or not HEX.fullmatch(revision):
            raise ValueError("Current test integration unavailable.")
        if VersionedPaymentSandboxEvidence.objects.filter(
            reference_digest=_sha(reference),
        ).exists():
            raise ValueError("This test transaction already has an immutable receipt.")
        payment=_fetch_test_payment(reference)
        verified=timezone.now()
        if (
            not isinstance(payment,dict) or payment.get("domain")!="test"
            or payment.get("reference")!=reference or payment.get("status")!="success"
            or type(payment.get("amount")) is not int or payment["amount"]!=expected_amount_minor
            or payment.get("currency")!="GHS" or type(payment.get("id")) is not int
            or payment["id"]<=0 or not isinstance(payment.get("paid_at"),str)
        ):
            raise ValueError("Exact verified test transaction required.")
        paid=parse_datetime(payment["paid_at"])
        if (
            paid is None or paid.utcoffset() is None
            or not timedelta(0)<=verified-paid<=timedelta(days=30)
        ):
            raise ValueError("Exact verified test transaction required.")
        fields={
            "catalog_revision":revision,"runtime_manifest_digest":manifest,
            "integration_identity":integration,"reference_digest":_sha(reference),
            "transaction_digest":_sha("paystack:test:"+str(payment["id"])),
            "amount_minor":expected_amount_minor,"currency":"GHS","provider_domain":"test",
            "provider_paid_at":paid,"verified_at":verified,
        }
        fields["verification_digest"]=_evidence_digest(fields)
        with transaction.atomic(),connection.cursor() as cursor:
            if (
                current_gateway_domain()!="test" or checkout_integration_identity()!=integration
                or pricing_catalog_revision()!=revision
                or _physical_target(cursor,manifest,None) is None
            ):
                raise ValueError("Test integration changed before evidence persistence.")
            # A test transaction may not be relabelled as proof of another
            # runtime manifest, catalog, integration or repeated approval.
            if VersionedPaymentSandboxEvidence.objects.filter(
                reference_digest=fields["reference_digest"],
            ).exists() or VersionedPaymentSandboxEvidence.objects.filter(
                transaction_digest=fields["transaction_digest"],
            ).exists():
                raise ValueError("This test transaction already has an immutable receipt.")
            return VersionedPaymentSandboxEvidence.objects.create(**fields)
    except (DatabaseError,httpx.HTTPError,TypeError,KeyError):
        raise ValueError("Test payment verification unavailable.") from None


def sandbox_policy_valid(policy,*,require_current_gateway=True,allow_revoked=False):
    """The commercial owner must explicitly bind a real verified test receipt."""
    if (
        policy is None or policy.gateway_domain not in {"test","live"}
        or policy.sandbox_evidence_id is None
        or (policy.revoked_at is not None and not allow_revoked)
    ):
        return False
    try:
        evidence=policy.sandbox_evidence
        fields={name:getattr(evidence,name) for name in (
            "catalog_revision","runtime_manifest_digest","integration_identity","reference_digest",
            "transaction_digest","amount_minor","currency","provider_domain",
            "provider_paid_at","verified_at",
        )}
        if (
            evidence.verification_digest!=_evidence_digest(fields)
            or evidence.catalog_revision!=policy.catalog_revision
            or evidence.runtime_manifest_digest!=policy.runtime_manifest_digest
            or evidence.currency!="GHS" or evidence.provider_domain!="test"
            or any(not HEX.fullmatch(fields[name]) for name in (
                "catalog_revision","runtime_manifest_digest","integration_identity",
                "reference_digest","transaction_digest",
            ))
            or not timedelta(0)<=policy.approved_at-evidence.verified_at<=timedelta(days=7)
            or evidence.provider_paid_at>evidence.verified_at
            or (policy.gateway_domain=="test"
                and policy.integration_identity!=evidence.integration_identity)
        ):
            return False
        if require_current_gateway:
            return (
                policy.gateway_domain==current_gateway_domain()
                and policy.integration_identity==checkout_integration_identity()
                and policy.catalog_revision==pricing_catalog_revision()
            )
        return True
    except (DatabaseError,ValueError,TypeError,AttributeError):
        return False


def payment_domain_matches(policy,payment):
    # Historical isolated finance-only records have no enabled checkout
    # authority. Every actually payable policy must bind an explicit mode.
    if not policy.gateway_domain and policy.sandbox_evidence_id is None:
        return True
    return sandbox_policy_valid(policy,require_current_gateway=False,allow_revoked=True) and (
        isinstance(payment,dict) and payment.get("domain")==policy.gateway_domain
    )
