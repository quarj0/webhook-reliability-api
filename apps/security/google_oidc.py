"""Google authorization-code login using PKCE and locally verified OIDC ID tokens."""

import base64
import hashlib
import json
import secrets
import time
from urllib.parse import urlencode

import httpx
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from django.conf import settings
from django.core.cache import cache
from django.core.exceptions import ImproperlyConfigured
from django.shortcuts import redirect
from django.urls import reverse
from rest_framework.exceptions import ValidationError

from apps.security.passwordless import require_secure_transport

AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
JWK_URL = "https://www.googleapis.com/oauth2/v3/certs"


def _b64(data):
    return base64.urlsafe_b64decode(data + "=" * (-len(data) % 4))


def _redirect_uri(request):
    return request.build_absolute_uri(reverse("console-google-callback"))


def _download_google_jwks():
    response = httpx.get(JWK_URL, timeout=8.0)
    response.raise_for_status()
    jwks = response.json()
    if not isinstance(jwks, dict) or not isinstance(jwks.get("keys"), list):
        raise ValueError("Invalid Google key set.")
    cache.set("auth:google:jwks", jwks, timeout=1800)
    return jwks


def _oauth_config():
    client_id = getattr(settings, "GOOGLE_OAUTH_CLIENT_ID", "")
    client_secret = getattr(settings, "GOOGLE_OAUTH_CLIENT_SECRET", "")
    if not client_id or not client_secret:
        raise ImproperlyConfigured(
            "Google sign-in credentials have not been configured."
        )
    return client_id, client_secret


def start_google(request):
    require_secure_transport(request)
    client_id, _ = _oauth_config()
    state = secrets.token_urlsafe(32)
    nonce = secrets.token_urlsafe(32)
    verifier = secrets.token_urlsafe(64)
    request.session["google_oidc"] = {
        "state": state,
        "nonce": nonce,
        "verifier": verifier,
        "issued": int(time.time()),
    }
    request.session.modified = True
    challenge = (
        base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
        .rstrip(b"=")
        .decode()
    )
    query = urlencode(
        {
            "client_id": client_id,
            "redirect_uri": _redirect_uri(request),
            "response_type": "code",
            "scope": "openid email profile",
            "state": state,
            "nonce": nonce,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            "prompt": "select_account",
        }
    )
    return redirect(f"{AUTH_URL}?{query}")


def verify_id_token(token, *, audience, nonce):
    """Pin RS256 and Google's JWKS, then validate all identity claims."""
    try:
        header_segment, payload_segment, signature_segment = token.split(".")
        if len(token) > 16000:
            raise ValueError("oversized token")
        header = json.loads(_b64(header_segment))
        claims = json.loads(_b64(payload_segment))
        if not isinstance(header, dict) or not isinstance(claims, dict):
            raise ValueError("invalid token claims")
        if header.get("alg") != "RS256" or not isinstance(header.get("kid"), str):
            raise ValueError("unsupported token algorithm")
        jwks = cache.get("auth:google:jwks")
        was_cached = jwks is not None
        if jwks is None:
            jwks = _download_google_jwks()

        def find_signing_key(value):
            return next(
                (
                    key
                    for key in value["keys"]
                    if key.get("kid") == header["kid"]
                    and key.get("kty") == "RSA"
                    and key.get("alg", "RS256") == "RS256"
                    and key.get("use", "sig") == "sig"
                ),
                None,
            )

        key = find_signing_key(jwks)
        if key is None and was_cached:
            # Google rotated signing keys. Refresh once, not on every failure.
            key = find_signing_key(_download_google_jwks())
        if key is None:
            raise ValueError("Unknown Google signing key.")
        n = int.from_bytes(_b64(key["n"]), "big")
        e = int.from_bytes(_b64(key["e"]), "big")
        public_key = rsa.RSAPublicNumbers(e, n).public_key()
        public_key.verify(
            _b64(signature_segment),
            f"{header_segment}.{payload_segment}".encode(),
            padding.PKCS1v15(),
            hashes.SHA256(),
        )
        now = int(time.time())
        if claims.get("iss") not in (
            "accounts.google.com",
            "https://accounts.google.com",
        ):
            raise ValueError("bad issuer")
        if claims.get("aud") != audience or claims.get("nonce") != nonce:
            raise ValueError("bad audience or nonce")
        if not isinstance(claims.get("exp"), int) or claims["exp"] <= now:
            raise ValueError("expired token")
        if not isinstance(claims.get("iat"), int) or claims["iat"] > now + 60:
            raise ValueError("bad issued time")
        if not isinstance(claims.get("sub"), str) or not claims["sub"]:
            raise ValueError("missing subject")
        if claims.get("email_verified") not in (True, "true"):
            raise ValueError("unverified Google email")
        if not isinstance(claims.get("email"), str) or "@" not in claims["email"]:
            raise ValueError("missing verified email")
        return claims
    except (
        ValueError,
        KeyError,
        StopIteration,
        TypeError,
        InvalidSignature,
        json.JSONDecodeError,
        httpx.HTTPError,
    ):
        raise ValidationError("Could not verify Google identity.") from None


def finish_google(request):
    require_secure_transport(request)
    session = request.session.pop("google_oidc", None)
    if not isinstance(session, dict):
        raise ValidationError("Google sign-in request expired.")
    if int(time.time()) - session.get("issued", 0) > 600:
        raise ValidationError("Google sign-in request expired.")
    if not secrets.compare_digest(str(request.GET.get("state", "")), session["state"]):
        raise ValidationError("Google sign-in request expired.")
    code = request.GET.get("code", "")
    if not code or request.GET.get("error"):
        raise ValidationError("Google sign-in was not completed.")
    client_id, client_secret = _oauth_config()
    try:
        response = httpx.post(
            TOKEN_URL,
            data={
                "code": code,
                "client_id": client_id,
                "client_secret": client_secret,
                "redirect_uri": _redirect_uri(request),
                "grant_type": "authorization_code",
                "code_verifier": session["verifier"],
            },
            timeout=10.0,
        )
        response.raise_for_status()
        id_token = response.json()["id_token"]
    except httpx.HTTPError, KeyError, ValueError:
        raise ValidationError("Google sign-in could not be completed.") from None
    return verify_id_token(id_token, audience=client_id, nonce=session["nonce"])
