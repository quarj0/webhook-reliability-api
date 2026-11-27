"""Project encrypted Shopify source configuration into the Go data plane."""

import base64
import json
import logging
import os

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from django.core.exceptions import ImproperlyConfigured

from apps.ingress.models import EventRoute, IncomingSource

logger = logging.getLogger(__name__)


def inbound_config_key(encoded):
    try:
        key = base64.b64decode(encoded, validate=True)
    except ValueError:
        key = b""
    if len(key) != 32:
        raise ValueError("Set HOOKSTRIDE_GO_INBOUND_CONFIG_KEY to a base64-encoded 32-byte key.")
    return key


def seal_shopify_sources(project_id, key):
    cipher = AESGCM(key)
    sealed = []
    sources = IncomingSource.objects.filter(
        project_id=project_id,
        is_active=True,
        provider=IncomingSource.Provider.SHOPIFY,
        routing=IncomingSource.Routing.RULES,
        reference_path="",
    ).order_by("id")
    routes = EventRoute.objects.filter(
        source__in=sources,
        is_active=True,
        endpoint__is_active=True,
        endpoint__project_id=project_id,
        event_pattern__in=("*", "shopify.event"),
        match_path="",
        match_value="",
    ).order_by("source_id", "endpoint_id")
    by_source = {}
    for source, destination in routes.values_list("source_id", "endpoint_id"):
        by_source.setdefault(source, set()).add(str(destination))
    for source in sources:
        destinations = by_source.get(source.id)
        if not destinations:
            continue
        try:
            secret = source.get_signing_secret()
        except (ImproperlyConfigured, ValueError):
            logger.warning("A Shopify source could not be synchronized. Check ingress encryption.")
            continue
        if len(secret) < 16:
            continue
        nonce = os.urandom(12)
        aad = f"hookstride:go-inbound:v1:{project_id}:{source.id}".encode("ascii")
        payload = json.dumps(
            {
                "id": str(source.id),
                "project": str(project_id),
                "provider": "shopify",
                "secret": secret,
                "routes": [
                    {"event_pattern": "shopify.event", "destination": destination}
                    for destination in sorted(destinations)
                ],
            }
        ).encode()
        sealed.append((source.id, nonce + cipher.encrypt(nonce, payload, aad)))
    return tuple(sealed)


def sync_inbound_sources(cursor, project_id, configs):
    if configs:
        cursor.executemany(
            """INSERT INTO hookstride_data.inbound_source_configs
                   (id, project_id, config, expires_at)
               VALUES (%s, %s, %s, statement_timestamp() + interval '5 minutes')
               ON CONFLICT (id) DO UPDATE
               SET config = EXCLUDED.config, expires_at = EXCLUDED.expires_at
               WHERE inbound_source_configs.project_id = EXCLUDED.project_id""",
            [(source_id, project_id, payload) for source_id, payload in configs],
        )
        if cursor.rowcount != len(configs):
            # A source can never be reassigned across project boundaries.
            return False
    cursor.execute(
        """DELETE FROM hookstride_data.inbound_source_configs
           WHERE project_id = %s AND NOT (id = ANY(%s::uuid[]))""",
        (project_id, [source_id for source_id, _ in configs]),
    )
    return True
