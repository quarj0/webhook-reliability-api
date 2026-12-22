"""Project encrypted managed source configuration into the Go data plane."""

import base64
import json
import logging
import os

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.db.models import Q

from apps.ingress.models import EventRoute, IncomingSource, ReferenceBinding
from apps.ingress.native_setup import setup_providers_for_origin
from apps.ingress.route_conditions import (
    advanced_route_available,
    condition_signature,
    validate_conditions,
)
from apps.ingress.verification import valid_event_pattern, valid_match_path
from apps.webhooks.models import Endpoint, Project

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


def seal_managed_source_projection(
    project_id, key, *, fleet=False, trusted_reference_ids=None, trusted_reference_inert_ids=None,
):
    """Return sealed live configurations and exact source revisions, including tombstones."""
    cipher = AESGCM(key)
    sealed = []
    managed_filter = Q(provider=IncomingSource.Provider.SHOPIFY) | Q(
        provider=IncomingSource.Provider.CUSTOM, go_managed=True,
    )
    if fleet:
        # Active native sources must pass the current deployment/provider readiness
        # fence. Paused managed sources may always publish an inert tombstone.
        managed_filter |= Q(
            Q(provider__in=setup_providers_for_origin(settings.GO_INBOUND_ORIGIN))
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
    rule_sources = [
        source for source in managed
        if source.is_active and source.routing == IncomingSource.Routing.RULES
        and not source.reference_path
    ]
    reference_inventory = {
        source.id: source for source in managed
        if fleet and source.go_managed
        and source.provider == IncomingSource.Provider.CUSTOM
        and source.routing == IncomingSource.Routing.REFERENCE
        and source.project.environment == Project.Environment.PRODUCTION
    }
    reference_sources = []
    if settings.GO_TRUSTED_REFERENCE_ROLLOUT and trusted_reference_ids is not None:
        reference_sources = [
            source for source in reference_inventory.values()
            if source.is_active and source.project.django_admission_epoch is not None
            and (not source.reference_path or valid_match_path(source.reference_path))
        ]
    sources = rule_sources + reference_sources
    references = {source.id for source in reference_sources}
    routes = managed_route_rows(project_id, rule_sources)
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
                **({"reference_routing": True, "reference_path": source.reference_path}
                   if source.id in references else {}),
            }
        ).encode()
        sealed.append((source.id, nonce + cipher.encrypt(nonce, payload, aad)))
        revisions[source.id] = source.updated_at
        if source.id in references:
            trusted_reference_ids.add(source.id)
    if trusted_reference_inert_ids is not None:
        live = {source_id for source_id, _ in sealed}
        for source_id in reference_inventory.keys() - live:
            # Keep authoritative project/source identity while the encrypted
            # config is disabled; the restricted binding writer still needs
            # this row to retire an old binding without widening its scope.
            revisions[source_id] = reference_inventory[source_id].updated_at
            trusted_reference_inert_ids.add(source_id)
    return tuple(sealed), revisions


def sync_inbound_sources(
    cursor, project_id, configs, *, revisions=None, trusted_reference_ids=(),
    trusted_reference_inert_ids=(),
):
    revisions = revisions or {}
    inert = set(trusted_reference_inert_ids)
    live = {source_id for source_id, _ in configs}
    references = set(trusted_reference_ids)
    if inert & live or not (inert | references) <= revisions.keys() or not references <= live:
        return False
    if references:
        cursor.execute(
            """SELECT to_regclass('hookstride_data.inbound_reference_bindings') IS NOT NULL
                AND to_regclass('hookstride_data.inbound_reference_tombstones') IS NOT NULL
                AND to_regprocedure(
                    'hookstride_data.trusted_reference_publisher_ready(uuid)'
                ) IS NOT NULL
                AND (SELECT count(*) = 2 FROM pg_catalog.pg_attribute
                    WHERE attrelid=to_regclass('hookstride_data.inbound_source_configs')
                      AND attnum>0 AND NOT attisdropped AND (
                          (attname='trusted_reference_mode' AND atttypid='boolean'::regtype)
                          OR (attname='trusted_reference_published_epoch'
                              AND atttypid='uuid'::regtype)
                      ))""",
        )
        if not cursor.fetchone()[0]:
            # A Django-before-Go deployment cannot publish a reference-mode
            # snapshot. Preserve its retired identity without skipping normal
            # source updates or widening the retire authority.
            configs = [(source, payload) for source, payload in configs if source not in references]
            live -= references
            inert |= references
            references.clear()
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
    if references:
        cursor.execute("SAVEPOINT trusted_reference_projection")
        if not sync_trusted_reference_generation(cursor, project_id, live, references):
            cursor.execute("ROLLBACK TO SAVEPOINT trusted_reference_projection")
            cursor.execute(
                """UPDATE hookstride_data.inbound_source_configs
                   SET trusted_reference_mode=false, trusted_reference_published_epoch=NULL
                   WHERE project_id=%s AND id=ANY(%s::uuid[])""",
                (project_id, sorted(references)),
            )
        cursor.execute("RELEASE SAVEPOINT trusted_reference_projection")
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
    if inert:
        # This also runs with rollout disabled, including Django-before-Go
        # deploys. The generic expired tombstone works on the old schema.
        cursor.execute(
            """SELECT count(*) = 2 FROM pg_catalog.pg_attribute
               WHERE attrelid = to_regclass('hookstride_data.inbound_source_configs')
                 AND attnum > 0 AND NOT attisdropped
                 AND attname IN ('trusted_reference_mode', 'trusted_reference_published_epoch')""",
        )
        if cursor.fetchone()[0]:
            cursor.execute(
                """UPDATE hookstride_data.inbound_source_configs
                   SET trusted_reference_mode=false, trusted_reference_published_epoch=NULL
                   WHERE project_id=%s AND id=ANY(%s::uuid[])""",
                (project_id, sorted(inert)),
            )
    cursor.execute(
        """DELETE FROM hookstride_data.inbound_source_configs
           WHERE project_id = %s AND NOT (id = ANY(%s::uuid[]))""",
        (project_id, list(live | revisions.keys())),
    )
    return True


def sync_trusted_reference_generation(cursor, project_id, live, references):
    # In the privileged configuration transaction, rebuild on a new exact
    # activation or when a removed source is projected again. Ordinary
    # refreshes do not repeatedly enumerate the project's reference inventory.
    cursor.execute(
        """SELECT activation_id FROM hookstride_data.managed_inbound_authority
           WHERE project_id = %s AND prepared_allocation_id IS NULL
             AND expires_at > clock_timestamp() FOR SHARE""", (project_id,),
    )
    row = cursor.fetchone()
    if not row:
        return False
    activation = row[0]
    cursor.execute(
        """SELECT id FROM hookstride_data.inbound_source_configs
           WHERE project_id = %s AND id = ANY(%s::uuid[])
             AND trusted_reference_published_epoch IS DISTINCT FROM %s""",
        (project_id, sorted(references), activation),
    )
    refresh = [row[0] for row in cursor.fetchall()]
    if refresh:
        bindings = ReferenceBinding.objects.filter(
            source_id__in=refresh, source__project_id=project_id,
            endpoint__project_id=project_id, endpoint__transport=Endpoint.Transport.HTTP,
        ).order_by("source_id", "reference").values_list(
            "source_id", "reference", "endpoint_id", "id",
        )[:10001]
        bindings = list(bindings)
        if len(bindings) > 10000:
            # The highest approved plan cap is 10,000. Do not partly publish,
            # report a usable source, or scan an unexpected unbounded dataset.
            return False
        if bindings:
            # The source rows have already been locked by the configuration
            # upsert. Omit known same-scope retirements without treating them
            # as assignment conflicts that block the other live mappings.
            cursor.execute(
                """SELECT source_id,binding_id FROM hookstride_data.inbound_reference_tombstones
                   WHERE project_id=%s AND source_id=ANY(%s::uuid[])
                     AND binding_id=ANY(%s::uuid[])""",
                (project_id, refresh, [binding[3] for binding in bindings]),
            )
            retired = set(cursor.fetchall())
            bindings = [binding for binding in bindings if (binding[0], binding[3]) not in retired]
        if bindings:
            # The normal destination publisher only knows active destinations.
            # A paused target may not exist in a newly commissioned database
            # yet; preserve its binding without making delivery possible.
            # The ordinary publisher will activate the same row on resume.
            cursor.execute(
                """INSERT INTO hookstride_data.destinations
                       (project_id,id,name,active,transport)
                   SELECT %s, endpoint_id, '', false, 'http'
                   FROM unnest(%s::uuid[]) AS endpoint(endpoint_id)
                   ON CONFLICT(project_id,id) DO NOTHING""",
                (project_id, sorted({binding[2] for binding in bindings})),
            )
        rows = ((project_id, *binding[:3], activation, binding[3])
                for binding in bindings)
        cursor.executemany(
            """INSERT INTO hookstride_data.inbound_reference_bindings AS existing
                   (project_id,source_id,reference,destination_id,activation_id,binding_id)
               SELECT candidate.* FROM (VALUES
                   (%s::uuid,%s::uuid,%s::text,%s::uuid,%s::uuid,%s::uuid)
               ) candidate(project_id,source_id,reference,destination_id,activation_id,binding_id)
               WHERE NOT EXISTS (SELECT FROM hookstride_data.inbound_reference_tombstones retired
                   WHERE retired.binding_id=candidate.binding_id)
               ON CONFLICT(project_id,source_id,reference) DO UPDATE
               SET activation_id=EXCLUDED.activation_id
               WHERE existing.destination_id=EXCLUDED.destination_id
                 AND existing.binding_id=EXCLUDED.binding_id""", rows,
        )
        if cursor.rowcount != len(bindings):
            return False
    # The exact activation and encrypted snapshot are both committed before
    # the Go callback caller can obtain a registration acknowledgement.
    cursor.execute(
        """UPDATE hookstride_data.inbound_source_configs
           SET trusted_reference_mode = (id = ANY(%s::uuid[])),
               trusted_reference_published_epoch = CASE
                   WHEN id = ANY(%s::uuid[]) THEN %s ELSE NULL END
           WHERE project_id = %s AND id = ANY(%s::uuid[])""",
        (sorted(references), sorted(references), activation, project_id, sorted(live)),
    )
    return cursor.rowcount == len(live)
