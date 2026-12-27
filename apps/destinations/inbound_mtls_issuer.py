"""Private managed client-certificate issuance. No customer private key crosses this boundary."""

import base64
import json
from datetime import timedelta
from pathlib import Path
from uuid import uuid4

import anyio
import httpx
from asgiref.sync import async_to_sync
from cryptography import x509
from cryptography.exceptions import InvalidSignature, UnsupportedAlgorithm
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, ed25519, rsa
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from cryptography.x509.oid import ExtendedKeyUsageOID, ExtensionOID, NameOID
from django.conf import settings
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from .mtls_api import MTLSPreparationUnavailable
from .mtls_entitlement import PaidMTLSAuthority

CSR_LIMIT = 16 * 1024
ISSUER_URL = "http://hookstride-mtls-issuer:8094/private/v1/client-certificates"
ISSUER_CA = Path("/run/mtls-issuer/issuer.crt")
DOMAIN = b"hookstride:mtls-client-issuer:v1\x00"
MAX_CERT_DAYS = 30


def issuer_authorizer():
    root = settings.SECRET_KEY.encode()
    if len(root) < 50:
        raise ValueError("A strong deployment secret is required.")
    seed = HKDF(
        algorithm=hashes.SHA256(),
        length=32,
        salt=None,
        info=b"hookstride:mtls-client-issuer-authorizer:ed25519:v1",
    ).derive(root)
    return ed25519.Ed25519PrivateKey.from_private_bytes(seed)


def _valid_public_key(key):
    return (
        isinstance(key, rsa.RSAPublicKey) and 2048 <= key.key_size <= 4096
        or isinstance(key, ec.EllipticCurvePublicKey)
        and isinstance(key.curve, (ec.SECP256R1, ec.SECP384R1, ec.SECP521R1))
        or isinstance(key, ed25519.Ed25519PublicKey)
    )


def parse_csr(value):
    try:
        raw = value.encode("ascii").strip()
        begin = b"-----BEGIN CERTIFICATE REQUEST-----"
        end = b"-----END CERTIFICATE REQUEST-----"
        if (
            len(raw) > CSR_LIMIT
            or not raw.startswith(begin)
            or not raw.endswith(end)
            or raw.count(begin) != 1
            or raw.count(end) != 1
        ):
            raise ValueError
        csr = x509.load_pem_x509_csr(raw)
        if (
            not csr.is_signature_valid
            or not _valid_public_key(csr.public_key())
            or len(csr.extensions) != 0
        ):
            raise ValueError
        return csr
    except (ValueError, TypeError, UnicodeError, UnsupportedAlgorithm, x509.DuplicateExtension):
        raise ValidationError("Provide a signed PEM CSR without requested extensions.") from None


def _b64(value):
    return base64.urlsafe_b64encode(value).rstrip(b"=").decode("ascii")


async def _issue(body, signature):
    with anyio.fail_after(3):
        async with httpx.AsyncClient(
            timeout=httpx.Timeout(2.5, connect=0.7),
            follow_redirects=False,
            trust_env=False,
        ) as client:
            async with client.stream(
                "POST",
                ISSUER_URL,
                content=body,
                headers={
                    "Content-Type": "application/json",
                    "X-Hookstride-Issuer-Authorization": signature,
                },
            ) as response:
                if (
                    response.status_code != 201
                    or response.headers.get_list("Content-Encoding") not in ([], ["identity"])
                    or response.headers.get_list("X-Hookstride-MTLS-Issuer") != ["v1"]
                ):
                    raise ValueError
                receipt = bytearray()
                async for chunk in response.aiter_raw():
                    if len(receipt) + len(chunk) > CSR_LIMIT:
                        raise ValueError
                    receipt.extend(chunk)
                decoded = json.loads(receipt)
                if not isinstance(decoded, dict) or set(decoded) != {"certificate_pem"}:
                    raise ValueError
                return decoded["certificate_pem"]


def _issuer_ca():
    with ISSUER_CA.open("rb") as file:
        raw = file.read(CSR_LIMIT + 1)
    if len(raw) > CSR_LIMIT:
        raise ValueError
    ca = x509.load_pem_x509_certificate(raw)
    now = timezone.now()
    if (
        not ca.extensions.get_extension_for_class(x509.BasicConstraints).value.ca
        or not ca.extensions.get_extension_for_class(x509.KeyUsage).value.key_cert_sign
        or not ca.not_valid_before_utc <= now < ca.not_valid_after_utc
    ):
        raise ValueError
    return ca


def _verified_receipt(pem, *, ca, csr, request_id, expires):
    if not isinstance(pem, str) or len(pem) > CSR_LIMIT:
        raise ValueError
    raw = pem.encode("ascii").strip()
    cert = x509.load_pem_x509_certificate(raw)
    if raw != cert.public_bytes(serialization.Encoding.PEM).strip():
        raise ValueError
    cert.verify_directly_issued_by(ca)
    now = timezone.now()
    usage = cert.extensions.get_extension_for_class(x509.KeyUsage).value
    public_format = (serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)
    if (
        cert.public_key().public_bytes(*public_format)
        != csr.public_key().public_bytes(*public_format)
        or cert.subject != x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, str(request_id))])
        or cert.serial_number <= 0
        or not now - timedelta(minutes=2) <= cert.not_valid_before_utc <= now
        or now >= cert.not_valid_after_utc
        or cert.not_valid_after_utc > min(expires, ca.not_valid_after_utc)
        or cert.extensions.get_extension_for_class(x509.BasicConstraints).value.ca
        or not usage.digital_signature
        or any((usage.content_commitment, usage.key_encipherment, usage.data_encipherment,
                usage.key_agreement, usage.key_cert_sign, usage.crl_sign))
        or list(cert.extensions.get_extension_for_class(x509.ExtendedKeyUsage).value)
        != [ExtendedKeyUsageOID.CLIENT_AUTH]
        or any(
            ext.oid not in (
                ExtensionOID.BASIC_CONSTRAINTS,
                ExtensionOID.KEY_USAGE,
                ExtensionOID.EXTENDED_KEY_USAGE,
                ExtensionOID.AUTHORITY_KEY_IDENTIFIER,
                ExtensionOID.SUBJECT_KEY_IDENTIFIER,
            )
            for ext in cert.extensions
        )
    ):
        raise ValueError
    return cert


def issue_client_certificate(project, authority, csr, *, days):
    """Called only inside the fully scoped workspace credential transaction."""
    try:
        now = timezone.now()
        ca = _issuer_ca()
        expires = min(
            now + timedelta(days=min(days, MAX_CERT_DAYS)),
            authority.valid_until,
            ca.not_valid_after_utc,
        ).replace(microsecond=0)
        if expires <= now + timedelta(minutes=1):
            raise ValueError
        request_id = uuid4()
        is_paid = isinstance(authority, PaidMTLSAuthority)
        body = json.dumps(
            {
                "authority_epoch": str(authority.epoch) if is_paid else "",
                "authority_id": str(authority.subscription_id if is_paid else authority.pk),
                "authority_kind": "subscription" if is_paid else "contract",
                "csr_der": _b64(csr.public_bytes(serialization.Encoding.DER)),
                "expires_at": int(expires.timestamp()),
                "issued_at": int(now.timestamp()),
                "project_id": str(project.pk),
                "request_id": str(request_id),
                "workspace_id": str(project.account_id),
            },
            ensure_ascii=True,
            separators=(",", ":"),
            sort_keys=True,
        ).encode("ascii")
        signature = _b64(issuer_authorizer().sign(DOMAIN + body))
        pem = async_to_sync(_issue)(body, signature)
        cert = _verified_receipt(pem, ca=ca, csr=csr, request_id=request_id, expires=expires)
        return (
            cert.public_bytes(serialization.Encoding.PEM).decode("ascii"),
            cert.fingerprint(hashes.SHA256()).hex(),
            cert.not_valid_after_utc,
            format(cert.serial_number, "x"),
        )
    except (
        OSError,
        ValueError,
        TypeError,
        UnicodeError,
        TimeoutError,
        RecursionError,
        httpx.HTTPError,
        UnsupportedAlgorithm,
        InvalidSignature,
        x509.ExtensionNotFound,
        x509.DuplicateExtension,
    ):
        raise MTLSPreparationUnavailable() from None
