"""Validate and encrypt prepared destination-specific TLS client identities."""

import hashlib
import json
import re
from dataclasses import dataclass
from datetime import datetime
from urllib.parse import urlsplit

from cryptography import x509
from cryptography.exceptions import InvalidSignature, UnsupportedAlgorithm
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, ed25519, rsa
from cryptography.x509.oid import ExtendedKeyUsageOID
from django.views.decorators.debug import sensitive_variables

from apps.ingress.secrets import decrypt_secret, encrypt_secret
from apps.webhooks.security import validate_public_webhook_url

CERTIFICATE_LIMIT = 64 * 1024
PRIVATE_KEY_LIMIT = 32 * 1024
CERTIFICATE_CHAIN_LIMIT = 8
INVALID_CREDENTIAL = "Provide a valid client certificate chain and matching private key."
_CERT_RE = re.compile(
    rb"-----BEGIN CERTIFICATE-----\r?\n(?:[A-Za-z0-9+/=]+\r?\n)+"
    rb"-----END CERTIFICATE-----",
)
_KEY_RE = re.compile(
    rb"-----BEGIN (PRIVATE KEY|RSA PRIVATE KEY|EC PRIVATE KEY)-----\r?\n"
    rb"(?:[A-Za-z0-9+/=]+\r?\n)+-----END \1-----",
)


@dataclass(frozen=True)
class CredentialMetadata:
    fingerprint: str
    valid_from: datetime
    valid_until: datetime


def receiver_url_digest(url):
    return hashlib.sha256(url.encode("utf-8")).hexdigest()


def require_https_receiver(url):
    validate_public_webhook_url(url, resolve_dns=False)
    parsed = urlsplit(url)
    if parsed.scheme != "https" or parsed.port not in (None, 443):
        raise ValueError("Client certificate delivery requires HTTPS on port 443.")


def _certificates(pem_bytes):
    chain = []
    remaining = pem_bytes.strip()
    while remaining:
        match = _CERT_RE.match(remaining)
        if len(chain) == CERTIFICATE_CHAIN_LIMIT or match is None:
            raise ValueError
        chain.append(x509.load_pem_x509_certificate(match.group() + b"\n"))
        remaining = remaining[match.end() :].strip()
    if not chain:
        raise ValueError
    return chain


def _extension(certificate, extension_type):
    try:
        return certificate.extensions.get_extension_for_class(extension_type).value
    except x509.ExtensionNotFound:
        return None


@sensitive_variables("certificate_pem", "private_key_pem", "key_bytes", "private")
def validate_client_identity(certificate_pem, private_key_pem, *, now):
    try:
        if (
            not isinstance(certificate_pem, str)
            or not isinstance(private_key_pem, str)
            or not 1 <= len(certificate_pem) <= CERTIFICATE_LIMIT
            or not 1 <= len(private_key_pem) <= PRIVATE_KEY_LIMIT
        ):
            raise ValueError
        chain = _certificates(certificate_pem.encode("ascii"))
        key_bytes = private_key_pem.encode("ascii").strip()
        if _KEY_RE.fullmatch(key_bytes) is None:
            raise ValueError
        leaf = chain[0]
        valid_from = max(cert.not_valid_before_utc for cert in chain)
        valid_until = min(cert.not_valid_after_utc for cert in chain)
        if not valid_from <= now < valid_until:
            raise ValueError
        basic = _extension(leaf, x509.BasicConstraints)
        usage = _extension(leaf, x509.KeyUsage)
        eku = _extension(leaf, x509.ExtendedKeyUsage)
        if (
            (basic is not None and basic.ca)
            or (usage is not None and not usage.digital_signature)
            or eku is None
            or ExtendedKeyUsageOID.CLIENT_AUTH not in eku
        ):
            raise ValueError
        for child, issuer in zip(chain, chain[1:], strict=False):
            basic = _extension(issuer, x509.BasicConstraints)
            usage = _extension(issuer, x509.KeyUsage)
            if basic is None or not basic.ca or (usage is not None and not usage.key_cert_sign):
                raise ValueError
            child.verify_directly_issued_by(issuer)
        private = serialization.load_pem_private_key(key_bytes, password=None)
        if not isinstance(
            private, (rsa.RSAPrivateKey, ec.EllipticCurvePrivateKey, ed25519.Ed25519PrivateKey)
        ):
            raise ValueError
        if isinstance(private, rsa.RSAPrivateKey) and private.key_size < 2048:
            raise ValueError
        if isinstance(private, ec.EllipticCurvePrivateKey) and not isinstance(
            private.curve,
            (ec.SECP256R1, ec.SECP384R1, ec.SECP521R1),
        ):
            raise ValueError
        encoding = serialization.Encoding.DER
        fmt = serialization.PublicFormat.SubjectPublicKeyInfo
        if private.public_key().public_bytes(encoding, fmt) != leaf.public_key().public_bytes(
            encoding,
            fmt,
        ):
            raise ValueError
        return CredentialMetadata(leaf.fingerprint(hashes.SHA256()).hex(), valid_from, valid_until)
    except ValueError, TypeError, UnicodeError, InvalidSignature, UnsupportedAlgorithm:
        raise ValueError(INVALID_CREDENTIAL) from None


def _associated_identity(endpoint, generation, enterprise_contract_id):
    project = endpoint.project
    digest = receiver_url_digest(endpoint.url)
    return (
        f"hookstride:delivery-mtls:v2:{project.account_id}:{project.pk}:"
        f"{project.environment}:{endpoint.pk}:{digest}:{generation}:{enterprise_contract_id}"
    )


def _credential_identity(
    endpoint, generation, *, enterprise_contract_id=None,
    paid_subscription_id=None, paid_security_epoch=None,
    versioned_purchase_id=None, versioned_activation_digest=None,
):
    if versioned_purchase_id is not None or versioned_activation_digest is not None:
        if (
            versioned_purchase_id is None or not isinstance(versioned_activation_digest, str)
            or len(versioned_activation_digest) != 64
            or any(c not in '0123456789abcdef' for c in versioned_activation_digest)
            or any(v is not None for v in (
                enterprise_contract_id, paid_subscription_id, paid_security_epoch,
            ))
        ):
            raise ValueError(INVALID_CREDENTIAL)
        project = endpoint.project
        return (
            f"hookstride:delivery-mtls:v4:{project.account_id}:{project.pk}:"
            f"{project.environment}:{endpoint.pk}:{receiver_url_digest(endpoint.url)}:"
            f"{generation}:{versioned_purchase_id}:{versioned_activation_digest}"
        )
    if enterprise_contract_id is not None:
        if paid_subscription_id is not None or paid_security_epoch is not None:
            raise ValueError(INVALID_CREDENTIAL)
        return _associated_identity(endpoint, generation, enterprise_contract_id)
    if paid_subscription_id is None or paid_security_epoch is None:
        raise ValueError(INVALID_CREDENTIAL)
    project = endpoint.project
    return (
        f"hookstride:delivery-mtls:v3:{project.account_id}:{project.pk}:"
        f"{project.environment}:{endpoint.pk}:{receiver_url_digest(endpoint.url)}:"
        f"{generation}:{paid_subscription_id}:{paid_security_epoch}"
    )


@sensitive_variables("certificate_pem", "private_key_pem")
def encrypt_client_identity(
    endpoint, generation, certificate_pem, private_key_pem, **binding,
):
    return encrypt_secret(
        json.dumps({"certificate_pem": certificate_pem, "private_key_pem": private_key_pem}),
        _credential_identity(endpoint, generation, **binding),
    )


@sensitive_variables("raw")
def decrypt_client_identity(endpoint, credential):
    # Intended only for the future authenticated configuration publisher.
    # If a destination URL or canonical project scope changes, old
    # ciphertext cannot be opened under the new context.
    if (
        credential.endpoint_id != endpoint.pk
        or credential.revoked_at is not None
        or credential.receiver_url_digest != receiver_url_digest(endpoint.url)
    ):
        raise ValueError(INVALID_CREDENTIAL)
    raw = decrypt_secret(
        credential.credential_ciphertext,
        _credential_identity(
            endpoint, credential.generation,
            enterprise_contract_id=credential.enterprise_contract_id,
            paid_subscription_id=credential.paid_subscription_id,
            paid_security_epoch=credential.paid_security_epoch,
            versioned_purchase_id=credential.versioned_purchase_id,
            versioned_activation_digest=credential.versioned_activation_digest,
        ),
    )
    return json.loads(raw)
