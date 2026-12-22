import base64
import hashlib
import hmac
import json
import os
from urllib.parse import urlsplit
from uuid import UUID

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from django.core.exceptions import ImproperlyConfigured, ValidationError
from psycopg.types.json import Jsonb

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


def sync_destination_dispatch_policies(cursor, project_id, handoff, policies):
    # The outer fleet publisher has already serialized and verified this exact
    # project, current workspace and handoff epoch in its target transaction.
    for destination_id, revision, policy in policies:
        concurrency, rate = policy["concurrency"] or {}, policy["rate"] or {}
        retry = Jsonb(policy["retry"]) if policy.get("retry") is not None else None
        cursor.execute(
            """INSERT INTO hookstride_data.destination_delivery_policies AS old
                   (project_id,destination_id,handoff_epoch,revision,mode,max_concurrency,
                    requests,period_seconds,burst,retry_policy)
               SELECT p.id,d.id,%s,%s,%s,%s,%s,%s,%s,%s
               FROM hookstride_data.projects p
               JOIN hookstride_data.destinations d ON d.project_id=p.id
               WHERE p.id=%s AND p.delivery_authority_handoff_epoch=%s AND p.active
                 AND d.id=%s AND d.active AND d.transport='http'
               ON CONFLICT(project_id,destination_id) DO UPDATE SET
                 handoff_epoch=excluded.handoff_epoch,revision=excluded.revision,mode=excluded.mode,
                 max_concurrency=excluded.max_concurrency,requests=excluded.requests,
                 period_seconds=excluded.period_seconds,burst=excluded.burst,
                 retry_policy=excluded.retry_policy,applied_at=clock_timestamp()
               WHERE old.handoff_epoch<>excluded.handoff_epoch OR old.revision<excluded.revision""",
            (
                handoff, revision, concurrency.get("mode"), concurrency.get("max"),
                rate.get("requests"),
                rate.get("period_seconds"), rate.get("burst"), retry,
                project_id, handoff, destination_id,
            ),
        )
        if cursor.rowcount == 0:
            cursor.execute(
                """SELECT 1 FROM hookstride_data.destination_delivery_policies
                   WHERE project_id=%s AND destination_id=%s AND handoff_epoch=%s
                     AND revision=%s
                     AND (mode,max_concurrency,requests,period_seconds,burst,retry_policy)
                         IS NOT DISTINCT FROM
                             (%s::text,%s::integer,%s::integer,%s::integer,%s::integer,%s::jsonb)""",
                (
                    project_id, destination_id, handoff, revision, concurrency.get("mode"),
                    concurrency.get("max"), rate.get("requests"), rate.get("period_seconds"),
                    rate.get("burst"), retry,
                ),
            )
            if cursor.fetchone() is None:
                raise RuntimeError(
                    "Destination dispatch policy projection lost its scope or revision."
                )


def sync_retry_receiver_identities(cursor, project_id, handoff, identities):
    if not identities:
        return
    ids, fingerprints = zip(*identities, strict=True)
    cursor.execute(
        """WITH scoped AS MATERIALIZED (
               SELECT d.id, entry.digest FROM unnest(%s::uuid[],%s::bytea[]) entry(id,digest)
               JOIN hookstride_data.destinations d ON d.id=entry.id AND d.project_id=%s
               JOIN hookstride_data.projects p ON p.id=d.project_id
               WHERE d.active AND d.transport='http' AND p.active
                 AND p.delivery_authority_handoff_epoch=%s
           ), changed AS (
               UPDATE hookstride_data.destinations d SET retry_receiver_sha256=s.digest
               FROM scoped s WHERE d.project_id=%s AND d.id=s.id
                 AND (d.retry_receiver_sha256 IS DISTINCT FROM s.digest
                      OR d.retry_receiver_generation=0)
           )
           SELECT count(*) FROM scoped""",
        (list(ids), list(fingerprints), project_id, handoff, project_id),
    )
    if cursor.fetchone()[0] != len(ids):
        raise RuntimeError("Destination retry receiver projection lost its scope.")


def read_dispatch_projection_receipts(cursor, project_id, handoff, policies):
    wanted = {destination_id: (revision, desired) for destination_id, revision, desired in policies}
    if not wanted:
        return ()
    cursor.execute(
        """SELECT q.destination_id,q.revision,LEAST(p.config_expires_at,m.expires_at)
           FROM hookstride_data.destination_delivery_policies q
           JOIN hookstride_data.projects p ON p.id=q.project_id
           JOIN hookstride_data.destination_delivery m USING(project_id,destination_id)
           WHERE q.project_id=%s AND p.active AND q.handoff_epoch=%s
             AND p.delivery_authority_handoff_epoch=q.handoff_epoch
             AND LEAST(p.config_expires_at,m.expires_at)>clock_timestamp()
             AND q.destination_id=ANY(%s::uuid[])""",
        (project_id, handoff, list(wanted)),
    )
    return tuple(
        (project_id, destination_id, handoff, revision, wanted[destination_id][1], deadline)
        for destination_id, revision, deadline in cursor.fetchall()
        if wanted[destination_id][0] == revision
    )


def record_dispatch_projection_receipts(receipts):
    from django.db.models import Q

    from apps.destinations.models import DestinationDispatchPolicy

    for project, destination, handoff, revision, desired, deadline in receipts:
        # A newer source edit can be pending while the previously published
        # effective policy remains visible. Never replace a newer receipt.
        DestinationDispatchPolicy.objects.filter(
            endpoint_id=destination, endpoint__project_id=project, endpoint__is_active=True,
            endpoint__project__django_admission_epoch=handoff, revision__gte=revision,
        ).filter(
            Q(applied_revision__isnull=True) | Q(applied_handoff__isnull=True)
            | ~Q(applied_handoff=handoff) | Q(applied_revision__lt=revision)
            | Q(applied_revision=revision, applied_until__lt=deadline)
        ).update(
            applied_revision=revision, applied_handoff=handoff, applied_policy=desired,
            applied_until=deadline,
        )
