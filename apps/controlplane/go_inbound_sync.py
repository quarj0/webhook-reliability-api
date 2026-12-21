"""Project encrypted managed source configuration into the Go data plane."""

import base64
import json
import logging
import os

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.db.models import Q

from apps.ingress.models import EventRoute, IncomingSource
from apps.ingress.native_setup import setup_providers_for_project
from apps.ingress.route_conditions import (
    advanced_route_available,
    condition_signature,
    validate_conditions,
)
from apps.ingress.verification import valid_event_pattern
from apps.webhooks.models import Project

logger = logging.getLogger(__name__)


def inbound_config_key(encoded):
    try:
        key = base64.b64decode(encoded, validate=True)
    except ValueError:
        key = b""
    if len(key) != 32:
        raise ValueError("Set HOOKSTRIDE_GO_INBOUND_CONFIG_KEY to a base64-encoded 32-byte key.")
    return key


MANAGED_ROUTE_FIELDS = (
    "event_pattern", "endpoint_id", "conditions", "condition_pattern", "condition_signature",
)


def managed_route_rows(project_id, sources):
    """The scoped, active route candidates accepted by the publication path."""
    return EventRoute.objects.filter(
        source__in=sources,
        is_active=True,
        endpoint__is_active=True,
        endpoint__project_id=project_id,
        match_path="",
        match_value="",
    ).filter(
        ~Q(source__provider="shopify")
        | Q(event_pattern__in=("*", "shopify.event"))
        | Q(condition_pattern__in=("*", "shopify.event")),
    ).order_by("source_id", "event_pattern", "endpoint_id")


def managed_route_payload(source, pattern, destination, conditions, typed_pattern, signature,
                          *, fleet=False):
    """Return the exact publishable rule, or None for an ineligible candidate."""
    route = {"event_pattern": pattern, "destination": str(destination)}
    if conditions or typed_pattern or signature:
        if pattern or not typed_pattern or not signature or not conditions:
            return None
        if not advanced_route_available(source, fleet_preparation=fleet):
            return None
        try:
            normalized = validate_conditions(conditions)
        except ValueError:
            return None
        if (
            signature != condition_signature(normalized)
            or not valid_event_pattern(typed_pattern)
        ):
            return None
        route["event_pattern"] = typed_pattern
        route["conditions"] = normalized
    elif not valid_event_pattern(pattern):
        return None
    return route


def seal_managed_sources(project_id, key, *, fleet=False):
    return seal_managed_source_projection(project_id, key, fleet=fleet)[0]


def seal_managed_source_projection(project_id, key, *, fleet=False):
    """Return sealed live configurations and exact source revisions, including pauses."""
    cipher = AESGCM(key)
    sealed = []
    managed_filter = Q(provider=IncomingSource.Provider.SHOPIFY) | Q(
        provider=IncomingSource.Provider.CUSTOM, go_managed=True,
    )
    if fleet:
        # Active native sources must pass the current project/provider rollout
        # fence. Paused managed sources may always publish an inert tombstone.
        managed_filter |= Q(
            Q(provider__in=setup_providers_for_project(project_id, settings.GO_INBOUND_ORIGIN))
            | Q(is_active=False),
            go_managed=True,
            project__environment=Project.Environment.PRODUCTION,
            project__django_admission_epoch__isnull=False,
        )
    managed = list(IncomingSource.objects.filter(
        managed_filter,
        project_id=project_id,
    ).order_by("id"))
    revisions = {source.id: source.updated_at for source in managed if not source.is_active}
    sources = [
        source for source in managed
        if source.is_active and source.routing == IncomingSource.Routing.RULES
        and not source.reference_path
    ]
    routes = managed_route_rows(project_id, sources)
    source_by_id = {source.id: source for source in sources}
    by_source = {}
    for source, *fields in routes.values_list("source_id", *MANAGED_ROUTE_FIELDS):
        route = managed_route_payload(source_by_id[source], *fields, fleet=fleet)
        if route is None:
            continue
        canonical = json.dumps(route, sort_keys=True, separators=(",", ":"))
        by_source.setdefault(source, set()).add(canonical)
    for source in sources:
        destinations = by_source.get(source.id)
        if not destinations and source.provider != IncomingSource.Provider.CUSTOM:
            continue
        try:
            secret = source.get_signing_secret()
        except (ImproperlyConfigured, ValueError):
            logger.warning("A Go source could not be synchronized. Check ingress encryption.")
            continue
        if len(secret) < 16:
            continue
        nonce = os.urandom(12)
        aad = f"hookstride:go-inbound:v1:{project_id}:{source.id}".encode("ascii")
        payload = json.dumps(
            {
                "id": str(source.id),
                "project": str(project_id),
                "provider": source.provider,
                "secret": secret,
                "routes": [
                    json.loads(route) for route in sorted(destinations or ())
                ],
            }
        ).encode()
        sealed.append((source.id, nonce + cipher.encrypt(nonce, payload, aad)))
        revisions[source.id] = source.updated_at
    return tuple(sealed), revisions


def sync_inbound_sources(cursor, project_id, configs, *, revisions=None):
    revisions = revisions or {}
    if configs:
        cursor.executemany(
            """INSERT INTO hookstride_data.inbound_source_configs
                   (id, project_id, config, expires_at, control_revision)
               VALUES (%s, %s, %s, statement_timestamp() + interval '5 minutes', %s)
               ON CONFLICT (id) DO UPDATE
               SET config = EXCLUDED.config, expires_at = EXCLUDED.expires_at,
                   control_revision = EXCLUDED.control_revision
               WHERE inbound_source_configs.project_id = EXCLUDED.project_id""",
            [
                (source_id, project_id, payload, revisions.get(source_id))
                for source_id, payload in configs
            ],
        )
        if cursor.rowcount != len(configs):
            # A source can never be reassigned across project boundaries.
            return False
    live = {source_id for source_id, _ in configs}
    paused = [(source_id, project_id, revision) for source_id, revision in revisions.items()
              if source_id not in live]
    if paused:
        # Expired, empty records are tombstones, not usable ingress configuration.
        # The same row lock used by acceptInbound fences in-flight stale snapshots.
        cursor.executemany(
            """INSERT INTO hookstride_data.inbound_source_configs
                   (id, project_id, config, expires_at, control_revision)
               VALUES (%s, %s, ''::bytea, statement_timestamp(), %s)
               ON CONFLICT (id) DO UPDATE
               SET config = EXCLUDED.config, expires_at = EXCLUDED.expires_at,
                   control_revision = EXCLUDED.control_revision
               WHERE inbound_source_configs.project_id = EXCLUDED.project_id""",
            paused,
        )
        if cursor.rowcount != len(paused):
            return False
    cursor.execute(
        """DELETE FROM hookstride_data.inbound_source_configs
           WHERE project_id = %s AND NOT (id = ANY(%s::uuid[]))""",
        (project_id, list(live | revisions.keys())),
    )
    return True
