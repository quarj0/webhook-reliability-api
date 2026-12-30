"""Explicitly delegated, endpoint-scoped customer operations. No project token is exposed."""

from urllib.parse import urlsplit
from uuid import UUID, uuid5

from django.http import Http404
from django.shortcuts import get_object_or_404
from rest_framework import serializers
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.response import Response

from apps.billing.ingress_capacity import require_ingress_slot
from apps.controlplane.models import WorkspaceAuditEvent
from apps.events import go_dashboard_replay, go_history
from apps.ingress.models import EventRoute, IncomingSource
from apps.ingress.route_lifecycle import _guard_last_route, _touch, _validate_runtime
from apps.webhooks.models import Endpoint, generate_signing_secret
from apps.webhooks.serializers import EndpointCreateSerializer, EndpointSerializer

from .models import EndpointMTLSCredential, PortalManagedEndpoint
from .portal import CACHE, digest, scope
from .reachability import require_reachable_destination

CAPABILITIES = ("history", "replay", "manage_endpoints")
MAX_CHILDREN = 10


def validate_capabilities(value):
    if (
        not isinstance(value, list)
        or any(type(v) is not str for v in value)
        or len(value) != len(set(value))
        or not set(value) <= set(CAPABILITIES)
        or ("replay" in value and "history" not in value)
    ):
        raise ValidationError(
            {"capabilities": "Choose valid capabilities; replay requires history."}
        )
    return sorted(value)


def _protected(endpoint):
    from apps.ingress.models import EndpointDeliveryContract

    contracts = EndpointDeliveryContract.objects.filter(endpoint=endpoint)
    return (
        contracts.exclude(auth_mode=EndpointDeliveryContract.Authentication.SIGNED).exists()
        or contracts.exclude(credential_ciphertext="").exists()
        or EndpointMTLSCredential.objects.filter(endpoint=endpoint).exists()
    )


def _owned(project, anchor, session, templates):
    """Fail closed on reassignment, changed URL, or changed route selectors."""
    result = {str(anchor.pk): (anchor, {str(row.pk): row for row in templates})}
    allowed = {str(row.pk): row for row in templates}
    for ownership in PortalManagedEndpoint.objects.filter(
        owner=anchor,
        destination__project=project,
        destination__transport="http",
        destination__is_active=True,
    ).select_related("destination"):
        mapping = ownership.route_map
        destination = ownership.destination
        if (
            not isinstance(mapping, dict)
            or not set(mapping) <= set(allowed)
            or digest(destination.url) != ownership.url_digest
        ):
            continue
        child_rows = {
            str(row.pk): row
            for row in EventRoute.objects.filter(
                pk__in=list(mapping.values()),
                endpoint=destination,
                source__project=project,
                source__is_active=True,
                source__routing="rules",
                is_source_default=False,
                match_path="",
                match_value="",
                conditions={},
                condition_pattern="",
            ).select_related("source")
        }
        if any(
            str(child) not in child_rows
            or child_rows[str(child)].source_id != allowed[parent].source_id
            or child_rows[str(child)].event_pattern != allowed[parent].event_pattern
            for parent, child in mapping.items()
        ):
            continue
        result[str(destination.pk)] = (
            destination,
            {str(child): child_rows[str(child)] for child in mapping.values()},
        )
    return result


def _public_endpoints(owned):
    return [
        {
            "id": str(endpoint.pk),
            "name": endpoint.name,
            "url": endpoint.url,
            "revision": endpoint.updated_at,
            "subscriptions": [
                {"id": str(row.pk), "event": row.event_pattern, "enabled": row.is_active}
                for row in routes.values()
            ],
        }
        for endpoint, routes in owned.values()
    ]


def portal_endpoint_inventory(project, anchor, session, templates):
    caps = set(session.capabilities) if isinstance(session.capabilities, list) else set()
    if not caps.intersection(CAPABILITIES):
        return []
    owned = _owned(project, anchor, session, templates)
    if "manage_endpoints" in caps:
        return _public_endpoints(owned)
    return [{"id": str(endpoint.pk), "name": endpoint.name} for endpoint, _ in owned.values()]


def _uuid(value):
    return serializers.UUIDField().run_validation(value)


def _fields(data, required):
    if not isinstance(data, dict) or set(data) != set(required):
        raise ValidationError("Provide only the fields required for this action.")


def _target(data, owned):
    endpoint = owned.get(str(_uuid(data.get("destination"))))
    if endpoint is None:
        raise Http404
    return endpoint


def _history(project, endpoint, page):
    if not go_history.uses_go_history(project):
        raise go_history.GoHistoryUnavailable
    page = serializers.IntegerField(min_value=1, max_value=50001).run_validation(page)
    offset = (page - 1) * 20
    data = go_history._read(
        project,
        "events/",
        {
            "endpoint": str(endpoint.pk),
            "limit": 20,
            "offset": offset,
        },
    )
    rows, count = data.get("results"), data.get("count")
    if (
        not isinstance(rows, list)
        or len(rows) > 20
        or type(count) is not int
        or count < 0
        or any(not isinstance(row, dict) or row.get("endpoint") != str(endpoint.pk) for row in rows)
    ):
        raise go_history.GoHistoryUnavailable
    if page > 1 and offset >= count:
        raise Http404
    clean = []
    for row in rows:
        try:
            event_id = str(UUID(row["id"]))
        except KeyError, ValueError, TypeError:
            raise go_history.GoHistoryUnavailable from None
        clean.append(
            {
                "id": event_id,
                "event_type": go_history.safe_text(row.get("event_type"), limit=160),
                "status": go_history.safe_text(row.get("status"), limit=40),
                "created_at": row.get("created_at"),
                "http_status": row.get("last_http_status"),
                "attempt_count": row.get("attempt_count"),
            }
        )
    return Response(
        {
            "results": clean,
            "page": page,
            "has_previous": page > 1,
            "has_next": offset + len(rows) < count,
        },
        headers=CACHE,
    )


def _audit(project, session, action, endpoint, metadata=None):
    WorkspaceAuditEvent.objects.create(
        account_id=project.account_id,
        actor_id=session.issuer.user_id,
        action="portal." + action,
        subject=str(endpoint.pk),
        metadata={"project_id": str(project.pk), **(metadata or {})},
    )


def _https_url(value):
    if not isinstance(value, str):
        raise ValidationError({"url": "Use a public HTTPS URL on port 443."})
    try:
        parsed = urlsplit(value)
        if parsed.scheme != "https" or parsed.port not in (None, 443):
            raise ValueError
    except TypeError, ValueError:
        raise ValidationError({"url": "Use a public HTTPS URL on port 443."}) from None
    return value


def _update_endpoint(project, endpoint, data, *, rotate=False):
    if _protected(endpoint):
        raise PermissionDenied(
            "Credential-protected destinations must be managed by the workspace."
        )
    if not rotate:
        form = EndpointSerializer(
            endpoint, data={"name": data["name"], "url": _https_url(data["url"])}, partial=True
        )
        form.is_valid(raise_exception=True)
        changed = form.validated_data["url"] != endpoint.url
        if changed:
            require_reachable_destination(project, form.validated_data["url"])
        endpoint = form.save()
    else:
        changed = True
    secret = None
    if changed:
        secret = generate_signing_secret(endpoint.signing_protocol)
        endpoint.signing_secret = secret
        endpoint.save(update_fields=["signing_secret", "updated_at"])
    return endpoint, secret


def self_service(request, project, anchor, session, templates, action):
    caps = set(session.capabilities) if isinstance(session.capabilities, list) else set()
    needed = {
        "history": {"history"},
        "history_detail": {"history"},
        "replay": {"history", "replay"},
        "endpoint_create": {"manage_endpoints"},
        "endpoint_update": {"manage_endpoints"},
        "endpoint_rotate": {"manage_endpoints"},
        "endpoint_toggle": {"manage_endpoints"},
    }[action]
    if not needed <= caps:
        raise PermissionDenied("This portal link does not grant that action.")
    owned = _owned(project, anchor, session, templates)
    data = request.data
    if action == "history":
        _fields(data, ("action", "destination", "page"))
        endpoint, _ = _target(data, owned)
        return _history(project, endpoint, data["page"])
    if action == "history_detail":
        _fields(data, ("action", "destination", "event"))
        endpoint, _ = _target(data, owned)
        event = go_history.event_detail(project, _uuid(data["event"]))
        if event.get("endpoint") != str(endpoint.pk) or event.get("transport") != "http":
            raise Http404
        attempts = [
            {
                key: attempt.get(key)
                for key in (
                    "attempt_number",
                    "status_code",
                    "duration_ms",
                    "receiver_response_ms",
                    "created_at",
                )
            }
            for attempt in event.get("attempts", [])
            if isinstance(attempt, dict)
        ]
        return Response({"id": event["id"], "attempts": attempts}, headers=CACHE)
    if action == "replay":
        if not go_history.uses_go_history(project):
            raise go_history.GoHistoryUnavailable
        _fields(data, ("action", "destination", "event"))
        endpoint, _ = _target(data, owned)
        event_id = _uuid(data["event"])
        # The private history receipt, not a caller-provided destination, owns the event.
        event = go_history.event_detail(project, event_id)
        if event.get("endpoint") != str(endpoint.pk) or event.get("transport") != "http":
            raise Http404
        request_id = uuid5(session.test_id, "portal-replay:" + str(event_id))
        try:
            code, receipt = go_dashboard_replay.replay(project, event_id, request_id)
        except go_dashboard_replay.GoReplayUnavailable as exc:
            return Response({"detail": str(exc.detail)}, status=503, headers=CACHE)
        WorkspaceAuditEvent.objects.get_or_create(
            account_id=project.account_id,
            actor_id=session.issuer.user_id,
            action="portal.replay_requested",
            subject=str(request_id),
            defaults={
                "metadata": {
                    "project_id": str(project.pk),
                    "destination_id": str(endpoint.pk),
                    "source_id": str(event_id),
                }
            },
        )
        return Response(receipt, status=code, headers=CACHE)
    if action == "endpoint_create":
        _fields(data, ("action", "request_id", "name", "url", "routes"))
        request_id = _uuid(data["request_id"])
        prior = PortalManagedEndpoint.objects.filter(owner=anchor, creation_id=request_id).first()
        if prior:
            if str(prior.destination_id) not in owned:
                raise Http404
            return Response(
                {"destination": str(prior.destination_id), "existing": True}, headers=CACHE
            )
        if PortalManagedEndpoint.objects.filter(owner=anchor).count() >= MAX_CHILDREN:
            raise ValidationError("This customer has reached the portal endpoint limit.")
        ids = serializers.ListField(
            child=serializers.UUIDField(), min_length=1, max_length=100
        ).run_validation(data["routes"])
        approved = {str(row.pk): row for row in templates}
        if len(set(ids)) != len(ids) or any(str(key) not in approved for key in ids):
            raise Http404
        form = EndpointCreateSerializer(data={"name": data["name"], "url": _https_url(data["url"])})
        form.is_valid(raise_exception=True)
        require_reachable_destination(project, form.validated_data["url"])
        # Workspace and project are already locked by PortalCustomer. Lock sources in a
        # deterministic order and revalidate each exact template before publishing.
        templates_to_copy = [approved[str(key)] for key in ids]
        sources = {
            str(source.pk): source
            for source in IncomingSource.objects.select_for_update()
            .filter(
                project=project,
                pk__in=[row.source_id for row in templates_to_copy],
            )
            .order_by("pk")
        }
        for row in templates_to_copy:
            source = sources.get(str(row.source_id))
            if source is None:
                raise Http404
            _validate_runtime(project, source, enabling=row.is_active)
        destination = form.save(project=project)
        mapping = {}
        for row in templates_to_copy:
            source = sources[str(row.source_id)]
            require_ingress_slot(project, "route")
            child = EventRoute.objects.create(
                source=source,
                endpoint=destination,
                event_pattern=row.event_pattern,
                is_active=row.is_active,
            )
            mapping[str(row.pk)] = str(child.pk)
        for source in sources.values():
            _touch(source)
        PortalManagedEndpoint.objects.create(
            owner=anchor,
            destination=destination,
            creation_id=request_id,
            url_digest=digest(destination.url),
            route_map=mapping,
        )
        _audit(project, session, "endpoint_created", destination)
        return Response(
            {"destination": str(destination.pk), "signing_secret": destination.signing_secret},
            status=201,
            headers=CACHE,
        )
    if action == "endpoint_toggle":
        _fields(data, ("action", "destination", "route", "enabled"))
        destination, routes = _target(data, owned)
        route = routes.get(str(_uuid(data["route"])))
        if route is None or type(data["enabled"]) is not bool:
            raise Http404
        source = get_object_or_404(
            IncomingSource.objects.select_for_update(),
            pk=route.source_id,
            project=project,
            is_active=True,
        )
        route = get_object_or_404(
            EventRoute.objects.select_for_update(), pk=route.pk, endpoint=destination, source=source
        )
        if route.is_active != data["enabled"]:
            if data["enabled"]:
                _validate_runtime(project, source, enabling=True)
                if destination.pk != anchor.pk:
                    mapping = PortalManagedEndpoint.objects.get(
                        owner=anchor, destination=destination
                    )
                    parent_id = next(
                        (k for k, v in mapping.route_map.items() if v == str(route.pk)), None
                    )
                    if not any(str(t.pk) == parent_id and t.is_active for t in templates):
                        raise PermissionDenied("The workspace has disabled this subscription.")
                require_ingress_slot(project, "route")
            else:
                _guard_last_route(project, source, route)
            route.is_active = data["enabled"]
            route.save(update_fields=["is_active"])
            _touch(source)
            if destination.pk == anchor.pk:
                for template in templates:
                    if template.pk == route.pk:
                        template.is_active = route.is_active
                session.scope_digest = scope(anchor, templates)
                session.save(update_fields=["scope_digest"])
        _audit(
            project,
            session,
            "subscription_updated",
            destination,
            {"route_id": str(route.pk), "enabled": data["enabled"]},
        )
        return Response({"updated": True}, headers=CACHE)
    if action == "endpoint_update":
        _fields(data, ("action", "destination", "revision", "name", "url"))
    else:
        _fields(data, ("action", "destination", "revision"))
    destination, _ = _target(data, owned)
    destination = get_object_or_404(
        Endpoint.objects.select_for_update(), pk=destination.pk, project=project, transport="http"
    )
    revision = serializers.DateTimeField().run_validation(data["revision"])
    if destination.updated_at != revision:
        return Response(
            {"detail": "Destination changed. Refresh before trying again."},
            status=409,
            headers=CACHE,
        )
    old_url = destination.url
    destination, secret = _update_endpoint(
        project, destination, data, rotate=action == "endpoint_rotate"
    )
    if destination.pk == anchor.pk:
        session.scope_digest = scope(destination, templates)
        session.save(update_fields=["scope_digest"])
    elif old_url != destination.url:
        PortalManagedEndpoint.objects.filter(owner=anchor, destination=destination).update(
            url_digest=digest(destination.url),
        )
    _audit(
        project,
        session,
        "endpoint_rotated" if action == "endpoint_rotate" else "endpoint_updated",
        destination,
    )
    return Response(
        {
            "destination": str(destination.pk),
            "signing_secret": secret,
            "revision": destination.updated_at,
        },
        headers=CACHE,
    )
