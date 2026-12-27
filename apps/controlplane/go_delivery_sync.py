import base64
import hashlib
import hmac
import json
import os
from urllib.parse import urlsplit
from uuid import UUID

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from django.core.exceptions import ImproperlyConfigured, ValidationError

from apps.ingress.delivery_contracts import validate_field_map
from apps.webhooks.security import validate_public_webhook_url
from apps.webhooks.signing_secrets import decrypt_signing_secret
from apps.webhooks.standard_webhooks import decode_secret


def delivery_config_key(value: str) -> bytes:
    try:
        key = base64.b64decode(value, validate=True)
    except ValueError:
        key = b""
    if len(key) != 32:
        raise ValueError("Set HOOKSTRIDE_GO_DELIVERY_CONFIG_KEY to a base64-encoded 32-byte key.")
    return key


def seal_destinations(
    project_id: UUID, destinations, key: bytes, *, contracts=None, auto_replay=None,
    extended_recovery=False,
) -> tuple[tuple[tuple[UUID, bytes], ...], dict[UUID, bytes]]:
    cipher = AESGCM(key)
    sealed = []
    replay_policies = {}
    for row in destinations:
        destination_id, url, signing_ciphertext, signing_protocol, standard_ciphertext = row
        if signing_protocol == "standard_webhooks":
            signing_ciphertext = standard_ciphertext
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
        except (ValueError, ImproperlyConfigured, ValidationError):
            raise ValidationError(
                "Each active delivery destination needs HTTPS on port 443 "
                "and an encrypted signing key."
            ) from None
        nonce = os.urandom(12)
        version = "v1"
        config = {"url": url, "secret": secret}
        # Retain v1 for untouched destinations during a rolling upgrade.
        # Membership is explicit: an invalid stored contract must never turn
        # into a legacy envelope or copy a different destination's settings.
        if contracts is not None and destination_id in contracts:
            version = "v2"
            try:
                contract = contracts[destination_id]
                if contract is None or contract.endpoint_id != destination_id:
                    raise ValueError
                mode = contract.payload_format
                mapping = validate_field_map(contract.field_map) if mode == "mapped" else {}
                auth_mode = contract.auth_mode
                credential = contract.get_credential() if auth_mode != "signed" else ""
                if (
                    mode not in {"envelope", "raw", "mapped"}
                    or auth_mode not in {"signed", "bearer", "api_key"}
                    or (auth_mode != "signed" and (
                        not 1 <= len(credential) <= 512
                        or any(not 33 <= ord(character) <= 126 for character in credential)
                    ))
                ):
                    raise ValueError
            except (ValueError, ImproperlyConfigured):
                raise ValidationError("A Go destination delivery contract is invalid.") from None
            config.update(
                payload_contract={"payload_format": mode, "field_map": mapping},
                auth_mode=auth_mode, credential=credential,
            )
        if signing_protocol == "standard_webhooks":
            try:
                decode_secret(secret)
            except ValueError:
                raise ValidationError(
                    "A Standard Webhooks destination signing key is invalid."
                ) from None
            version = "v3"
            config["signing_protocol"] = signing_protocol
        elif signing_protocol != "hookstride_hmac":
            raise ValidationError("A destination signing protocol is invalid.")
        aad = f"hookstride:go-destination:{version}:{project_id}:{destination_id}".encode("ascii")
        epoch = (auto_replay or {}).get(destination_id)
        if epoch is not None:
            # Bind eligibility to this opt-in and exact receiver configuration.
            # Resealing unchanged configuration does not change its identity.
            identity = json.dumps(config, sort_keys=True, separators=(",", ":"))
            message = f"hookstride:auto-replay:v1:{project_id}:{destination_id}:{epoch}:{identity}"
            policy = hmac.digest(key, message.encode(), "sha256")
            replay_policies[destination_id] = policy
            config["auto_replay_policy"] = policy.hex()
        if extended_recovery:
            config["extended_recovery"] = True
        payload = json.dumps(config).encode()
        sealed.append((destination_id, nonce + cipher.encrypt(nonce, payload, aad)))
    return tuple(sealed), replay_policies


def sync_destination_delivery(
    cursor, project_id, configs, replay_policies, *, preserve_required=(),
):
    if configs:
        cursor.executemany(
            """INSERT INTO hookstride_data.destination_delivery
                   (project_id, destination_id, config, auto_replay_policy,
                    auto_replay_config_digest, auto_replay_activated_at, expires_at)
               VALUES (%s, %s, %s, %s, %s, statement_timestamp(),
                       statement_timestamp() + interval '5 minutes')
               ON CONFLICT (project_id, destination_id) DO UPDATE
               SET config = EXCLUDED.config, auto_replay_policy = EXCLUDED.auto_replay_policy,
                   auto_replay_config_digest = EXCLUDED.auto_replay_config_digest,
                   auto_replay_activated_at = CASE
                       WHEN EXCLUDED.auto_replay_policy IS NULL THEN NULL
                       WHEN destination_delivery.auto_replay_policy = EXCLUDED.auto_replay_policy
                         AND destination_delivery.auto_replay_config_digest =
                             sha256(destination_delivery.config)
                       THEN COALESCE(destination_delivery.auto_replay_activated_at,
                                     EXCLUDED.auto_replay_activated_at)
                       ELSE EXCLUDED.auto_replay_activated_at
                   END,
                   expires_at = EXCLUDED.expires_at""",
            [
                (
                    project_id, destination_id, blob, replay_policies.get(destination_id),
                    hashlib.sha256(blob).digest() if destination_id in replay_policies else None,
                )
                for destination_id, blob in configs
            ],
        )
    # Keep the destination assigned to the project worker after opt-out.
    # A running synthetic worker must never pick up the managed backlog.
    cursor.execute(
        """UPDATE hookstride_data.destination_delivery
           SET config = ''::bytea, auto_replay_policy = NULL, auto_replay_config_digest = NULL,
               auto_replay_activated_at = NULL,
               expires_at = LEAST(expires_at, statement_timestamp())
           WHERE project_id = %s AND NOT (destination_id = ANY(%s::uuid[]))
             AND octet_length(config) > 0""",
        (project_id, [destination_id for destination_id, _ in configs] + list(preserve_required)),
    )
