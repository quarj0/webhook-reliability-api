"""Verify a dedicated Cloudflare Access application's signed operator identity."""

import re
from functools import lru_cache
from time import monotonic

import httpx
import jwt
from django.conf import settings

_TEAM = re.compile(r"https://[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.cloudflareaccess\.com")
_AUDIENCE = re.compile(r"[a-f0-9]{64}")
_TOKEN_CHARS = frozenset(
    "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_-"
)


def _valid_token(assertion: str) -> bool:
    if len(assertion) > 8192:
        return False
    parts = assertion.split(".")
    return len(parts) == 3 and all(
        part and all(char in _TOKEN_CHARS for char in part) for part in parts
    )


class AccessUnavailable(Exception):
    pass


@lru_cache(maxsize=4)
def access_keys(issuer: str, time_bucket: int) -> jwt.PyJWKSet | None:
    # Expire positive and negative lookups. Unknown key IDs never trigger
    # an immediate external request to a URL controlled by the incoming JWT.
    try:
        response = httpx.get(f"{issuer}/cdn-cgi/access/certs", timeout=3, follow_redirects=False)
        response.raise_for_status()
        return jwt.PyJWKSet.from_dict(response.json())
    except httpx.HTTPError, jwt.PyJWTError, ValueError, TypeError, KeyError:
        return None


def operator_email(assertion: str) -> str | None:
    issuer = settings.HOOKSTRIDE_OPS_ACCESS_ISSUER
    audience = settings.HOOKSTRIDE_OPS_ACCESS_AUD
    operators = settings.HOOKSTRIDE_OPS_OPERATOR_EMAILS
    if not (_TEAM.fullmatch(issuer) and _AUDIENCE.fullmatch(audience) and operators):
        raise AccessUnavailable
    if not _valid_token(assertion):
        return None
    try:
        header = jwt.get_unverified_header(assertion)
        if header.get("alg") != "RS256" or not isinstance(header.get("kid"), str):
            return None
        keys = access_keys(issuer, int(monotonic() // 120))
        if keys is None:
            raise AccessUnavailable
        key = keys[header["kid"]]
        if key.key_type != "RSA" or key.public_key_use not in {None, "sig"}:
            return None
        claims = jwt.decode(
            assertion,
            key.key,
            algorithms=["RS256"],
            issuer=issuer,
            audience=audience,
            options={"require": ["exp", "iat", "iss", "aud", "sub"]},
        )
    except jwt.PyJWTError, ValueError, TypeError, KeyError, OverflowError:
        return None
    email = claims.get("email")
    if (
        claims.get("type") == "app"
        and bool(claims["sub"])
        and isinstance(email, str)
        and email.casefold() in operators
    ):
        return email.casefold()
    return None


def authorized_operator(assertion: str) -> bool:
    return operator_email(assertion) is not None
