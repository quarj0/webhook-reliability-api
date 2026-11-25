import base64
import json
import os
from urllib.parse import urlsplit
from uuid import UUID

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from django.core.exceptions import ImproperlyConfigured, ValidationError

from apps.webhooks.security import validate_public_webhook_url
from apps.webhooks.signing_secrets import decrypt_signing_secret


def delivery_config_key(value: str) -> bytes:
    try:
        key = base64.b64decode(value, validate=True)
    except ValueError:
        key = b""
    if len(key) != 32:
        raise ValueError("Set HOOKSTRIDE_GO_DELIVERY_CONFIG_KEY to a base64-encoded 32-byte key.")
    return key


def seal_destinations(project_id: UUID, destinations, key: bytes) -> tuple[tuple[UUID, bytes], ...]:
    cipher = AESGCM(key)
    sealed = []
    for destination_id, url, signing_ciphertext in destinations:
        try:
            validate_public_webhook_url(url, resolve_dns=False)
            parsed = urlsplit(url)
            if (
                parsed.scheme != "https"
                or parsed.port not in (None, 443)
                or parsed.username is not None
            ):
                raise ValueError
            secret = decrypt_signing_secret(signing_ciphertext, destination_id, project_id)
        except ValueError, ImproperlyConfigured, ValidationError:
            raise ValidationError(
                "Each active delivery destination needs HTTPS on port 443 "
                "and an encrypted signing key."
            ) from None
        nonce = os.urandom(12)
        aad = f"hookstride:go-destination:v1:{project_id}:{destination_id}".encode("ascii")
        payload = json.dumps({"url": url, "secret": secret}).encode()
        sealed.append((destination_id, nonce + cipher.encrypt(nonce, payload, aad)))
    return tuple(sealed)


def sync_destination_delivery(cursor, project_id, configs):
    if configs:
        cursor.executemany(
            """INSERT INTO hookstride_data.destination_delivery
                   (project_id, destination_id, config, expires_at)
               VALUES (%s, %s, %s, statement_timestamp() + interval '5 minutes')
               ON CONFLICT (project_id, destination_id) DO UPDATE
               SET config = EXCLUDED.config, expires_at = EXCLUDED.expires_at""",
            [(project_id, destination_id, blob) for destination_id, blob in configs],
        )
    # Keep the destination assigned to the project worker after opt-out.
    # A running synthetic worker must never pick up the managed backlog.
    cursor.execute(
        """UPDATE hookstride_data.destination_delivery
           SET config = ''::bytea, expires_at = LEAST(expires_at, statement_timestamp())
           WHERE project_id = %s AND NOT (destination_id = ANY(%s::uuid[]))
             AND octet_length(config) > 0""",
        (project_id, [destination_id for destination_id, _ in configs]),
    )
