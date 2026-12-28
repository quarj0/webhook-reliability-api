#!/usr/bin/env python3
"""Disposable, single-workspace IdP fixture for Hookstride DEV acceptance only.

This is deliberately not a general-purpose IdP. It binds one canonical dev
SP/ACS, one random persistent subject and a random passcode, then refuses any
other input. Expose only through an existing HTTPS reverse proxy for the
duration of the isolated test. Never use it in production.
"""

import argparse
import base64
import html
import os
import secrets
import tempfile
import time
import uuid
import zlib
from functools import partial
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from defusedxml.ElementTree import fromstring

# The integration fixture explicitly uses the same real XMLSec signing
# command as the regression tests, not Hookstride's verification code.
from apps.security.saml_assertions import PROTOCOL, SAML
from tests.test_saml_assertions import _certificate, _document

MAX_BODY = 16_384
TTL = 300


class Fixture:
    def __init__(self, workspace, public_sso, directory):
        self.public_sso = public_sso
        self.origin = "https://" + urlsplit(public_sso).netloc
        base = f"https://api-dev.hookstride.com/control/v2/auth/saml/{workspace}/"
        self.entity_id = base + "metadata/"
        self.acs = base + "acs/"
        self.issuer = f"urn:hookstride:disposable-dev-idp:{workspace}"
        self.subject = "dev-subject-" + secrets.token_hex(16)
        self.passcode = secrets.token_urlsafe(24)
        self.directory = directory
        self.key, self.cert, _ = _certificate(directory, "dev-idp")
        self.key.chmod(0o600)
        (directory / "test-subject.txt").write_text(self.subject, encoding="utf-8")
        (directory / "test-passcode.txt").write_text(self.passcode, encoding="utf-8")
        (directory / "test-passcode.txt").chmod(0o600)
        self.pending = {}

    def start(self, values):
        if set(values) != {"SAMLRequest", "RelayState"} or any(
            len(v) != 1 for v in values.values()
        ):
            raise ValueError
        relay = values["RelayState"][0]
        if not 32 <= len(relay) <= 80:
            raise ValueError
        data = base64.b64decode(values["SAMLRequest"][0], validate=True)
        decompressor = zlib.decompressobj(wbits=-15)
        xml = decompressor.decompress(data, MAX_BODY + 1)
        if len(xml) > MAX_BODY or not decompressor.eof or decompressor.unused_data:
            raise ValueError
        request = fromstring(xml, forbid_dtd=True, forbid_entities=True, forbid_external=True)
        issuer = request.findall(SAML + "Issuer")
        request_id = request.get("ID", "")
        if (
            request.tag != PROTOCOL + "AuthnRequest"
            or request.get("Version") != "2.0"
            or request.get("Destination") != self.public_sso
            or request.get("AssertionConsumerServiceURL") != self.acs
            or len(issuer) != 1
            or issuer[0].text != self.entity_id
            or not 0 < len(request_id) <= 256
        ):
            raise ValueError
        now = time.monotonic()
        self.pending = {k: v for k, v in self.pending.items() if v[0] > now}
        if len(self.pending) >= 100:
            raise ValueError
        nonce = secrets.token_urlsafe(32)
        self.pending[nonce] = (now + TTL, request_id, relay)
        return nonce

    def complete(self, nonce, passcode):
        if not secrets.compare_digest(passcode, self.passcode):
            raise ValueError
        state = self.pending.pop(nonce, None)
        if not state or state[0] <= time.monotonic():
            raise ValueError
        _, request_id, relay = state
        root = _document()
        root.set("Destination", self.acs)
        root.set("InResponseTo", request_id)
        root.find(SAML + "Issuer").text = self.issuer
        assertion = root.find(SAML + "Assertion")
        assertion.find(SAML + "Issuer").text = self.issuer
        assertion.find(".//" + SAML + "NameID").text = self.subject
        assertion.find(".//" + SAML + "Audience").text = self.entity_id
        data = assertion.find(".//" + SAML + "SubjectConfirmationData")
        data.set("Recipient", self.acs)
        data.set("InResponseTo", request_id)
        # Fresh IDs for every signed assertion (fixture signing helper expects
        # these fixed IDs, so pass an isolated XMLSec signing directory and
        # rewrite the IDs and reference targets before signing).
        # The helper signs by ID, so generate new request-specific IDs here
        # using a tiny local copy of the signing command below.
        import subprocess
        from xml.etree import ElementTree as ET

        from apps.security.saml_assertions import DS

        ids = []
        for element in (root, assertion):
            identifier = "_" + secrets.token_hex(20)
            element.set("ID", identifier)
            element.find(".//" + DS + "Reference").set("URI", "#" + identifier)
            ids.append(identifier)
        with tempfile.TemporaryDirectory(dir=self.directory) as temp:
            folder = Path(temp)
            unsigned = folder / "unsigned.xml"
            partial_xml = folder / "assertion.xml"
            signed = folder / "response.xml"
            unsigned.write_bytes(ET.tostring(root, encoding="utf-8"))
            for identifier, source, target in (
                (ids[1], unsigned, partial_xml),
                (ids[0], partial_xml, signed),
            ):
                subprocess.run(
                    [
                        "xmlsec1",
                        "--sign",
                        "--privkey-pem",
                        f"{self.key},{self.cert}",
                        "--id-attr:ID",
                        "Response",
                        "--id-attr:ID",
                        "Assertion",
                        "--node-id",
                        identifier,
                        "--output",
                        str(target),
                        str(source),
                    ],
                    check=True,
                    timeout=10,
                    capture_output=True,
                )
            return relay, base64.b64encode(signed.read_bytes()).decode()


class Handler(BaseHTTPRequestHandler):
    def __init__(self, *args, fixture, **kwargs):
        self.fixture = fixture
        super().__init__(*args, **kwargs)

    # Request URLs contain RelayState, so don't record them.
    def log_message(self, *args):
        pass

    def send_page(self, body, status=200):
        content = (
            "<!doctype html><meta charset=utf-8><title>Disposable Hookstride dev IdP</title>" + body
        ).encode()
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'none'; frame-ancestors 'none'; form-action 'self' "
            + urlsplit(self.fixture.acs).scheme
            + "://"
            + urlsplit(self.fixture.acs).netloc,
        )
        self.send_header("Content-Length", str(len(content)))
        self.end_headers()
        self.wfile.write(content)

    def do_GET(self):
        if urlsplit(self.path).path != "/sso" or len(self.path) > MAX_BODY:
            return self.send_page("Unavailable.", 404)
        try:
            nonce = self.fixture.start(parse_qs(urlsplit(self.path).query, max_num_fields=2))
        except Exception:
            return self.send_page("Invalid dev authentication request.", 400)
        self.send_page(
            "<h1>Disposable dev identity provider</h1><p>No production accounts.</p>"
            '<form method="post" action="/sso"><input type="hidden" name="nonce" value="'
            + html.escape(nonce)
            + '"><label>Fixture passcode <input required type="password" '
            'name="passcode"></label><button>Authenticate test subject</button></form>'
        )

    def do_POST(self):
        if self.path != "/sso" or self.headers.get("Origin") != self.fixture.origin:
            return self.send_page("Invalid dev request.", 400)
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= MAX_BODY:
                raise ValueError
            fields = parse_qs(self.rfile.read(length).decode(), max_num_fields=2)
            if set(fields) != {"nonce", "passcode"} or any(len(v) != 1 for v in fields.values()):
                raise ValueError
            relay, assertion = self.fixture.complete(fields["nonce"][0], fields["passcode"][0])
        except Exception:
            return self.send_page("Invalid or expired dev proof.", 400)
        self.send_page(
            '<h1>Test subject authenticated</h1><form method="post" action="'
            + html.escape(self.fixture.acs)
            + '"><input type="hidden" name="RelayState" value="'
            + html.escape(relay)
            + '"><input type="hidden" name="SAMLResponse" value="'
            + html.escape(assertion)
            + '"><button>Return to Hookstride dev</button></form>'
        )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", required=True, type=uuid.UUID)
    parser.add_argument("--public-sso", required=True)
    parser.add_argument("--directory", type=Path, required=True)
    parser.add_argument("--port", type=int, default=9213)
    args = parser.parse_args()
    public = urlsplit(args.public_sso)
    if (
        public.scheme != "https"
        or not public.hostname
        or public.path != "/sso"
        or public.query
        or public.fragment
        or public.username
        or public.password
        or public.port not in (None, 443)
    ):
        parser.error("Use the exact HTTPS disposable IdP URL ending in /sso.")
    os.umask(0o077)
    args.directory.mkdir(mode=0o700, parents=False, exist_ok=False)
    fixture = Fixture(args.workspace, args.public_sso, args.directory)
    print("IdP entity ID:", fixture.issuer, flush=True)
    print("Public SSO URL:", fixture.public_sso, flush=True)
    print("Signing certificate:", fixture.cert, flush=True)
    print("Fixture subject and passcode files:", args.directory, flush=True)
    print(
        "Listening only on loopback. Place behind your temporary authorized HTTPS proxy.",
        flush=True,
    )
    HTTPServer(("127.0.0.1", args.port), partial(Handler, fixture=fixture)).serve_forever()


if __name__ == "__main__":
    main()
