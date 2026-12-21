import base64
import shutil
import subprocess
from datetime import timedelta
from types import SimpleNamespace
from xml.etree import ElementTree as ET

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID
from django.utils import timezone

from apps.security.saml_assertions import (
    BEARER,
    DS,
    ENVELOPED,
    EXCLUSIVE,
    PERSISTENT,
    PROTOCOL,
    SAML,
    SAMLRejected,
    prepare_authentication,
    verify_response,
)

IDP = "urn:example:local:idp"
SP = "https://sp.example.invalid/saml/metadata"
ACS = "https://sp.example.invalid/saml/acs"
REQUEST = "_request"
RSA = "http://www.w3.org/2001/04/xmldsig-more#rsa-sha256"
SHA = "http://www.w3.org/2001/04/xmlenc#sha256"


def _add(parent, tag, text=None, **attrib):
    element = ET.SubElement(parent, tag, attrib)
    element.text = text
    return element


def _signature(node):
    signature = _add(node, DS + "Signature")
    info = _add(signature, DS + "SignedInfo")
    _add(info, DS + "CanonicalizationMethod", Algorithm=EXCLUSIVE)
    _add(info, DS + "SignatureMethod", Algorithm=RSA)
    reference = _add(info, DS + "Reference", URI="#" + node.get("ID"))
    transforms = _add(reference, DS + "Transforms")
    _add(transforms, DS + "Transform", Algorithm=ENVELOPED)
    _add(transforms, DS + "Transform", Algorithm=EXCLUSIVE)
    _add(reference, DS + "DigestMethod", Algorithm=SHA)
    _add(reference, DS + "DigestValue")
    _add(signature, DS + "SignatureValue")
    return signature


def _certificate(tmp_path, name):
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, name)])
    now = timezone.now()
    cert = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(subject)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(days=1))
        .not_valid_after(now + timedelta(days=1))
        .sign(key, hashes.SHA256())
    )
    keyfile = tmp_path / (name + ".key")
    keyfile.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    certfile = tmp_path / (name + ".pem")
    certfile.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    return keyfile, certfile, cert.not_valid_after_utc


def _document():
    ET.register_namespace("saml", SAML[1:-1])
    ET.register_namespace("samlp", PROTOCOL[1:-1])
    ET.register_namespace("ds", DS[1:-1])
    now = timezone.now().replace(microsecond=0)
    stamp = (now - timedelta(seconds=1)).isoformat().replace("+00:00", "Z")
    expiry = (now + timedelta(minutes=3)).isoformat().replace("+00:00", "Z")
    response = ET.Element(
        PROTOCOL + "Response",
        {
            "ID": "_response",
            "Version": "2.0",
            "IssueInstant": stamp,
            "Destination": ACS,
            "InResponseTo": REQUEST,
        },
    )
    _add(response, SAML + "Issuer", IDP)
    _signature(response)
    status = _add(response, PROTOCOL + "Status")
    _add(status, PROTOCOL + "StatusCode", Value="urn:oasis:names:tc:SAML:2.0:status:Success")
    assertion = _add(
        response, SAML + "Assertion", ID="_assertion", Version="2.0", IssueInstant=stamp
    )
    _add(assertion, SAML + "Issuer", IDP)
    _signature(assertion)
    subject = _add(assertion, SAML + "Subject")
    _add(subject, SAML + "NameID", "employee-immutable-id", Format=PERSISTENT)
    confirmation = _add(subject, SAML + "SubjectConfirmation", Method=BEARER)
    _add(
        confirmation,
        SAML + "SubjectConfirmationData",
        Recipient=ACS,
        NotOnOrAfter=expiry,
        InResponseTo=REQUEST,
    )
    conditions = _add(assertion, SAML + "Conditions", NotBefore=stamp, NotOnOrAfter=expiry)
    restriction = _add(conditions, SAML + "AudienceRestriction")
    _add(restriction, SAML + "Audience", SP)
    authn = _add(assertion, SAML + "AuthnStatement", AuthnInstant=stamp)
    context = _add(authn, SAML + "AuthnContext")
    _add(
        context,
        SAML + "AuthnContextClassRef",
        "urn:oasis:names:tc:SAML:2.0:ac:classes:PasswordProtectedTransport",
    )
    return response


def _sign(tmp_path, document, key, cert):
    xmlsec = shutil.which("xmlsec1")
    assert xmlsec, "Install XMLSec's CLI before running SAML interoperability tests"
    unsigned = tmp_path / "unsigned.xml"
    partially_signed = tmp_path / "assertion.xml"
    fully_signed = tmp_path / "response.xml"
    unsigned.write_bytes(ET.tostring(document, encoding="utf-8"))
    for node, source, destination in (
        ("_assertion", unsigned, partially_signed),
        ("_response", partially_signed, fully_signed),
    ):
        subprocess.run(
            [
                xmlsec,
                "--sign",
                "--privkey-pem",
                f"{key},{cert}",
                "--id-attr:ID",
                "Response",
                "--id-attr:ID",
                "Assertion",
                "--node-id",
                node,
                "--output",
                str(destination),
                str(source),
            ],
            check=True,
            capture_output=True,
        )
    return base64.b64encode(fully_signed.read_bytes()).decode()


@pytest.fixture
def signed(tmp_path):
    key, cert, expiry = _certificate(tmp_path, "idp")
    config = SimpleNamespace(
        idp_entity_id=IDP,
        idp_signing_certificate=cert.read_text(),
        idp_sso_url="https://idp.example.invalid/sso",
        certificate_expires_at=expiry,
    )
    return config, _sign(tmp_path, _document(), key, cert)


def test_valid_pinned_response(signed):
    config, encoded = signed
    proof = verify_response(encoded, config=config, entity_id=SP, acs_url=ACS, request_id=REQUEST)
    assert proof.subject == "employee-immutable-id"
    assert proof.assertion_id == "_assertion"
    assert proof.response_id == "_response"


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("entity_id", "https://else.invalid/saml/metadata"),
        ("acs_url", "https://else.invalid/saml/acs"),
        ("request_id", "_other"),
    ],
)
def test_wrong_transaction_rejected(signed, field, value):
    config, encoded = signed
    context = dict(config=config, entity_id=SP, acs_url=ACS, request_id=REQUEST)
    context[field] = value
    with pytest.raises(SAMLRejected):
        verify_response(encoded, **context)


def test_wrong_signer_rejected(signed, tmp_path):
    config, encoded = signed
    _, cert, _ = _certificate(tmp_path, "untrusted")
    config.idp_signing_certificate = cert.read_text()
    with pytest.raises(SAMLRejected):
        verify_response(encoded, config=config, entity_id=SP, acs_url=ACS, request_id=REQUEST)


def test_subject_tampering_rejected(signed):
    config, encoded = signed
    tampered = base64.b64encode(
        base64.b64decode(encoded).replace(b"employee-immutable-id", b"other-member")
    ).decode()
    with pytest.raises(SAMLRejected):
        verify_response(tampered, config=config, entity_id=SP, acs_url=ACS, request_id=REQUEST)


def test_dtd_rejected(signed):
    config, _ = signed
    encoded = base64.b64encode(
        b'<!DOCTYPE x [<!ENTITY e SYSTEM "file:///etc/passwd">]><x>&e;</x>'
    ).decode()
    with pytest.raises(SAMLRejected):
        verify_response(encoded, config=config, entity_id=SP, acs_url=ACS, request_id=REQUEST)


def test_sp_redirect_binds_transaction(signed):
    from urllib.parse import parse_qs, urlsplit
    from zlib import decompress

    config, _ = signed
    relay = "z" * 48
    request_id, location = prepare_authentication(
        config=config, entity_id=SP, acs_url=ACS, relay_state=relay
    )
    parsed = urlsplit(location)
    assert parsed.hostname == "idp.example.invalid" and parsed.path == "/sso"
    query = parse_qs(parsed.query)
    assert query["RelayState"] == [relay]
    request = ET.fromstring(decompress(base64.b64decode(query["SAMLRequest"][0]), wbits=-15))
    assert request.get("ID") == request_id
    assert request.get("Destination") == config.idp_sso_url
    assert request.get("AssertionConsumerServiceURL") == ACS
    assert request.find(SAML + "Issuer").text == SP
    policy = request.find(PROTOCOL + "NameIDPolicy")
    assert policy.get("Format") == PERSISTENT
    assert policy.get("AllowCreate") == "false"


@pytest.mark.parametrize(
    "failure",
    [
        "issuer",
        "recipient",
        "audience",
        "in_response_to",
        "signature",
        "nameid",
        "duplicate_id",
        "expiry",
    ],
)
def test_signed_malformed_profiles_rejected(tmp_path, failure):
    key, cert, expiry = _certificate(tmp_path, "idp")
    config = SimpleNamespace(
        idp_entity_id=IDP,
        idp_signing_certificate=cert.read_text(),
        idp_sso_url="https://idp.example.invalid/sso",
        certificate_expires_at=expiry,
    )
    root = _document()
    assertion = root.find(SAML + "Assertion")
    subject = assertion.find(SAML + "Subject")
    data = subject.find(".//" + SAML + "SubjectConfirmationData")
    if failure == "issuer":
        assertion.find(SAML + "Issuer").text = "urn:untrusted"
    elif failure == "recipient":
        data.set("Recipient", "https://untrusted.invalid/callback")
    elif failure == "audience":
        assertion.find(".//" + SAML + "Audience").text = "urn:untrusted"
    elif failure == "in_response_to":
        data.set("InResponseTo", "_wrong")
    elif failure == "signature":
        root.find(".//" + DS + "SignatureMethod").set(
            "Algorithm", "http://www.w3.org/2000/09/xmldsig#rsa-sha1"
        )
    elif failure == "nameid":
        subject.find(SAML + "NameID").set(
            "Format", "urn:oasis:names:tc:SAML:1.1:nameid-format:emailAddress"
        )
    elif failure == "duplicate_id":
        data.set("id", "_assertion")
    elif failure == "expiry":
        data.set("NotOnOrAfter", (timezone.now() - timedelta(minutes=1)).isoformat())
    encoded = _sign(tmp_path, root, key, cert)
    with pytest.raises(SAMLRejected):
        verify_response(encoded, config=config, entity_id=SP, acs_url=ACS, request_id=REQUEST)
