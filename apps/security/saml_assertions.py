"""Strict, offline SAML SP protocol verification.

Only the pinned IdP certificate is trusted. The caller must consume the
correlated browser transaction and assertion ID atomically before admitting
the immutable subject to a workspace session. This module issues no token.
"""

import base64
from dataclasses import dataclass
from datetime import datetime, timedelta
from xml.etree import ElementTree as ET

from defusedxml.ElementTree import fromstring
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from saml2 import BINDING_HTTP_POST, BINDING_HTTP_REDIRECT
from saml2.client import Saml2Client
from saml2.config import SPConfig

SAML = "{urn:oasis:names:tc:SAML:2.0:assertion}"
PROTOCOL = "{urn:oasis:names:tc:SAML:2.0:protocol}"
DS = "{http://www.w3.org/2000/09/xmldsig#}"
META = "{urn:oasis:names:tc:SAML:2.0:metadata}"
PERSISTENT = "urn:oasis:names:tc:SAML:2.0:nameid-format:persistent"
BEARER = "urn:oasis:names:tc:SAML:2.0:cm:bearer"
EXCLUSIVE = "http://www.w3.org/2001/10/xml-exc-c14n#"
ENVELOPED = "http://www.w3.org/2000/09/xmldsig#enveloped-signature"
SIGNATURES = {
    "http://www.w3.org/2001/04/xmldsig-more#rsa-sha256",
    "http://www.w3.org/2001/04/xmldsig-more#rsa-sha384",
    "http://www.w3.org/2001/04/xmldsig-more#rsa-sha512",
    "http://www.w3.org/2001/04/xmldsig-more#ecdsa-sha256",
    "http://www.w3.org/2001/04/xmldsig-more#ecdsa-sha384",
    "http://www.w3.org/2001/04/xmldsig-more#ecdsa-sha512",
}
DIGESTS = {
    "http://www.w3.org/2001/04/xmlenc#sha256",
    "http://www.w3.org/2001/04/xmldsig-more#sha384",
    "http://www.w3.org/2001/04/xmlenc#sha512",
}
MAX_XML_BYTES = 128 * 1024
MAX_AGE = timedelta(minutes=5)


class SAMLRejected(Exception):
    """Expose a uniform denial without IdP content or personal data."""


@dataclass(frozen=True)
class VerifiedSAMLSubject:
    subject: str
    assertion_id: str
    response_id: str
    expires_at: datetime


def _require(condition):
    if not condition:
        raise SAMLRejected("Invalid SAML authentication response.")


def _only(parent, tag):
    nodes = parent.findall(tag)
    _require(len(nodes) == 1)
    return nodes[0]


def _timestamp(value):
    try:
        parsed = parse_datetime(value or "")
    except TypeError, ValueError:
        parsed = None
    _require(parsed is not None and timezone.is_aware(parsed))
    return parsed


def _signature(element):
    sig = _only(element, DS + "Signature")
    info = _only(sig, DS + "SignedInfo")
    _require(_only(info, DS + "CanonicalizationMethod").get("Algorithm") == EXCLUSIVE)
    _require(_only(info, DS + "SignatureMethod").get("Algorithm") in SIGNATURES)
    ref = _only(info, DS + "Reference")
    _require(ref.get("URI") == "#" + element.get("ID", ""))
    _require(_only(ref, DS + "DigestMethod").get("Algorithm") in DIGESTS)
    transforms = _only(ref, DS + "Transforms").findall(DS + "Transform")
    _require([node.get("Algorithm") for node in transforms] == [ENVELOPED, EXCLUSIVE])
    # No retrievable KeyInfo or detached content: trust metadata pin only.
    _require(not list(sig.iter(DS + "RetrievalMethod")) and not list(sig.iter(DS + "Object")))


def _preflight(encoded, config, entity_id, acs_url, request_id, now):
    _require(isinstance(encoded, str) and len(encoded) <= MAX_XML_BYTES * 2)
    try:
        raw = base64.b64decode(encoded, validate=True)
        _require(0 < len(raw) <= MAX_XML_BYTES)
        response = fromstring(raw, forbid_dtd=True, forbid_entities=True, forbid_external=True)
    except Exception:
        raise SAMLRejected("Invalid SAML authentication response.") from None
    _require(response.tag == PROTOCOL + "Response")
    _require(response.get("Version") == "2.0")
    _require(response.get("Destination") == acs_url and response.get("InResponseTo") == request_id)
    _require(_only(response, SAML + "Issuer").text == config.idp_entity_id)
    status = _only(_only(response, PROTOCOL + "Status"), PROTOCOL + "StatusCode")
    _require(status.get("Value") == "urn:oasis:names:tc:SAML:2.0:status:Success")
    assertion = _only(response, SAML + "Assertion")
    _require(len(list(response.iter(SAML + "Assertion"))) == 1)
    _require(len(list(response.iter(DS + "Signature"))) == 2)
    _require(not list(response.iter(SAML + "EncryptedAssertion")))
    _require(not list(response.iter(SAML + "Advice")))
    ids = [
        value
        for node in response.iter()
        for key, value in node.attrib.items()
        if key.rsplit("}", 1)[-1].lower() == "id"
    ]
    _require(len(ids) == len(set(ids)) and all(0 < len(value) <= 256 for value in ids))
    _require(bool(response.get("ID")) and bool(assertion.get("ID")))
    _require(assertion.get("Version") == "2.0")
    _require(_only(assertion, SAML + "Issuer").text == config.idp_entity_id)
    for element in (response, assertion):
        _signature(element)
        issued = _timestamp(element.get("IssueInstant"))
        _require(now - MAX_AGE <= issued <= now)
    subject = _only(assertion, SAML + "Subject")
    nameid = _only(subject, SAML + "NameID")
    _require(nameid.get("Format") == PERSISTENT and not len(nameid))
    _require(nameid.get("NameQualifier", config.idp_entity_id) == config.idp_entity_id)
    _require(nameid.get("SPNameQualifier", entity_id) == entity_id)
    _require(not nameid.get("SPProvidedID"))
    _require(nameid.text and 0 < len(nameid.text) <= 512 and nameid.text == nameid.text.strip())
    confirmation = _only(subject, SAML + "SubjectConfirmation")
    _require(confirmation.get("Method") == BEARER)
    data = _only(confirmation, SAML + "SubjectConfirmationData")
    _require(data.get("Recipient") == acs_url and data.get("InResponseTo") == request_id)
    _require(not data.get("Address") and not data.get("NotBefore"))
    confirmation_expiry = _timestamp(data.get("NotOnOrAfter"))
    _require(now < confirmation_expiry <= now + MAX_AGE)
    conditions = _only(assertion, SAML + "Conditions")
    _require(_timestamp(conditions.get("NotBefore")) <= now)
    conditions_expiry = _timestamp(conditions.get("NotOnOrAfter"))
    _require(now < conditions_expiry <= now + MAX_AGE)
    restriction = _only(conditions, SAML + "AudienceRestriction")
    _require(_only(restriction, SAML + "Audience").text == entity_id)
    _require(
        all(node.tag in {SAML + "AudienceRestriction", SAML + "OneTimeUse"} for node in conditions)
    )
    authn = _only(assertion, SAML + "AuthnStatement")
    time = _timestamp(authn.get("AuthnInstant"))
    _require(time <= now)
    if authn.get("SessionNotOnOrAfter"):
        session_expiry = _timestamp(authn.get("SessionNotOnOrAfter"))
        _require(now < session_expiry)
    else:
        session_expiry = conditions_expiry
    return VerifiedSAMLSubject(
        nameid.text,
        assertion.get("ID"),
        response.get("ID"),
        min(confirmation_expiry, conditions_expiry, session_expiry),
    )


def _client(config, *, entity_id, acs_url):
    # Build inline metadata locally from validated configuration; never
    # contact an IdP to fetch keys or metadata.
    entity = ET.Element(META + "EntityDescriptor", {"entityID": config.idp_entity_id})
    idp = ET.SubElement(
        entity,
        META + "IDPSSODescriptor",
        {
            "protocolSupportEnumeration": "urn:oasis:names:tc:SAML:2.0:protocol",
        },
    )
    key = ET.SubElement(idp, META + "KeyDescriptor", {"use": "signing"})
    info = ET.SubElement(key, DS + "KeyInfo")
    certs = ET.SubElement(info, DS + "X509Data")
    ET.SubElement(certs, DS + "X509Certificate").text = "".join(
        line for line in config.idp_signing_certificate.splitlines() if not line.startswith("-----")
    )
    ET.SubElement(
        idp,
        META + "SingleSignOnService",
        {
            "Binding": BINDING_HTTP_REDIRECT,
            "Location": config.idp_sso_url,
        },
    )
    client_config = SPConfig().load(
        {
            "entityid": entity_id,
            "metadata": {"inline": [ET.tostring(entity, encoding="unicode")]},
            "only_use_keys_in_metadata": True,
            "accepted_time_diff": 0,
            "service": {
                "sp": {
                    "endpoints": {"assertion_consumer_service": [(acs_url, BINDING_HTTP_POST)]},
                    "allow_unsolicited": False,
                    "want_assertions_signed": True,
                    "want_response_signed": True,
                    "authn_requests_signed": False,
                }
            },
        }
    )
    return Saml2Client(config=client_config)


def verify_response(encoded, *, config, entity_id, acs_url, request_id):
    """Validate a narrow, explicitly supported signed SAML profile."""
    now = timezone.now()
    _require(config.certificate_expires_at and now < config.certificate_expires_at)
    proof = _preflight(encoded, config, entity_id, acs_url, request_id, now)
    try:
        response = _client(
            config, entity_id=entity_id, acs_url=acs_url
        ).parse_authn_request_response(
            encoded,
            BINDING_HTTP_POST,
            outstanding={request_id: acs_url},
        )
        _require(response is not None)
        _require(response.name_id.text == proof.subject)
        _require(response.assertion.id == proof.assertion_id and response.id() == proof.response_id)
        _require(response.issuer() == config.idp_entity_id)
    except Exception:
        raise SAMLRejected("Invalid SAML authentication response.") from None
    return proof


def prepare_authentication(*, config, entity_id, acs_url, relay_state):
    """Create the SP-initiated request and return its exact outgoing location."""
    _require(config.certificate_expires_at and timezone.now() < config.certificate_expires_at)
    _require(isinstance(relay_state, str) and 32 <= len(relay_state) <= 80)
    try:
        request_id, info = _client(
            config,
            entity_id=entity_id,
            acs_url=acs_url,
        ).prepare_for_authenticate(
            entityid=config.idp_entity_id,
            relay_state=relay_state,
            binding=BINDING_HTTP_REDIRECT,
            nameid_format=PERSISTENT,
            allow_create=False,
            sign=False,
        )
        locations = [value for key, value in info["headers"] if key.lower() == "location"]
        _require(len(locations) == 1)
        _require(locations[0].startswith(config.idp_sso_url + "?"))
    except Exception:
        raise SAMLRejected("Unable to initiate SAML authentication.") from None
    return request_id, locations[0]
