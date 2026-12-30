"""Persist Testing-only dashboard resources without touching the live data plane."""

import hashlib
import secrets
from datetime import timedelta
from urllib.parse import urlsplit

from django.core.exceptions import ImproperlyConfigured
from django.db import transaction
from django.db.models import Count, Q
from django.utils import timezone
from django.views.decorators.debug import sensitive_variables
from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.exceptions import (
    APIException,
    NotFound,
    PermissionDenied,
    ValidationError,
)
from rest_framework.response import Response

from apps.billing.plan_policy import plan_resource_limits
from apps.billing.workspace_entitlements import effective_resource_plan
from apps.ingress.delivery_contracts import validate_field_map
from apps.ingress.models import (
    IncomingSource,
    TestingWorkspaceAPIKey,
    TestingWorkspaceDestination,
    TestingWorkspaceRoute,
    TestingWorkspaceSource,
)
from apps.ingress.native_setup import NATIVE_SETUP_PROVIDERS
from apps.ingress.route_conditions import validate_conditions
from apps.ingress.secrets import encrypt_secret
from apps.ingress.testing_workspace_api import (
    MANAGERS,
    SIMULATORS,
    BoundedTestingJSONParser,
    TestingWorkspaceView,
    _project,
    _StrictInput,
    _workspace,
)
from apps.ingress.verification import valid_event_pattern

# The shared provider catalog is immutable code metadata, not production data.
PROVIDERS = sorted(
    {value for value, _ in IncomingSource.Provider.choices} | set(NATIVE_SETUP_PROVIDERS)
)
SCOPE_OPTIONS = ("events:write", "events:read")
SOURCE_INVENTORY_LIMIT = 1024
CUSTOM_ROUTE_INVENTORY_LIMIT = 100
LIMITS = {
    "sources": SOURCE_INVENTORY_LIMIT, "destinations": 25,
    "routes": SOURCE_INVENTORY_LIMIT + CUSTOM_ROUTE_INVENTORY_LIMIT, "keys": 25,
}
CAPACITY = {
    "sources": ("active_sources", "ACTIVE_SOURCE_LIMIT"),
    "destinations": ("active_destinations", "ACTIVE_DESTINATION_LIMIT"),
    "routes": ("active_routes", "ACTIVE_ROUTE_LIMIT"),
    "keys": ("active_api_keys", "ACTIVE_API_KEY_LIMIT"),
}
MODELS = {
    "sources": TestingWorkspaceSource,
    "destinations": TestingWorkspaceDestination,
    "routes": TestingWorkspaceRoute,
    "keys": TestingWorkspaceAPIKey,
}


class TestingCredentialUnavailable(APIException):
    status_code = 503
    default_detail = "Testing signing material is temporarily unavailable."


class TestingResourceView(TestingWorkspaceView):
    parser_classes = [BoundedTestingJSONParser]


class NamedInput(_StrictInput):
    name = serializers.CharField(max_length=100)

    def validate_name(self, value):
        if any(ord(char) < 32 or ord(char) == 127 for char in value):
            raise ValidationError("Invalid resource name.")
        return value


class SourceInput(NamedInput):
    provider = serializers.ChoiceField(choices=PROVIDERS)
    is_active = serializers.BooleanField(default=True)


class DestinationInput(NamedInput):
    url = serializers.CharField(max_length=2048)
    signing_protocol = serializers.ChoiceField(choices=("legacy", "standard"), default="legacy")
    is_active = serializers.BooleanField(default=True)

    def validate_url(self, value):
        # A simulation never resolves DNS or connects to the URL. Reject user
        # information, control characters and fragments to prevent accidental
        # credential disclosure in Testing inventory.
        try:
            parsed = urlsplit(value)
            if (
                parsed.scheme not in ("http", "https")
                or not parsed.hostname
                or parsed.username is not None
                or parsed.fragment
                or any(ord(c) < 33 or ord(c) == 127 for c in value)
                or len(parsed.hostname) > 253
            ):
                raise ValueError()
            if parsed.port is not None and not 1 <= parsed.port <= 65535:
                raise ValueError()
        except ValueError:
            raise ValidationError("Provide an HTTP(S) receiver URL without credentials.") from None
        return value


class RouteInput(_StrictInput):
    source_id = serializers.UUIDField()
    destination_id = serializers.UUIDField()
    event_pattern = serializers.CharField(max_length=160, default="*")
    conditions = serializers.JSONField(default=dict)
    payload_format = serializers.ChoiceField(
        choices=("envelope", "raw", "mapped"), default="envelope"
    )
    field_map = serializers.JSONField(default=dict)
    source_default = serializers.BooleanField(required=False)
    is_active = serializers.BooleanField(default=True)

    def validate(self, attrs):
        if not valid_event_pattern(attrs["event_pattern"]):
            raise ValidationError("Use an exact event type or trailing wildcard.")
        try:
            attrs["conditions"] = validate_conditions(attrs["conditions"])
            if attrs["payload_format"] == "mapped":
                attrs["field_map"] = validate_field_map(attrs["field_map"])
            elif attrs["field_map"] != {}:
                raise ValueError()
        except ValueError, TypeError:
            raise ValidationError("Invalid bounded condition or field mapping.") from None
        if "source_default" in self.initial_data and type(
            self.initial_data["source_default"]
        ) is not bool:
            raise ValidationError("Supply an explicit source-default boolean.")
        if attrs.get("source_default") and not _plain_forwarding(attrs):
            raise ValidationError(
                "Testing default forwarding must be unfiltered and untransformed."
            )
        return attrs


class KeyInput(NamedInput):
    scopes = serializers.ListField(
        child=serializers.ChoiceField(choices=SCOPE_OPTIONS),
        min_length=1,
        max_length=2,
    )
    expires_days = serializers.IntegerField(min_value=1, max_value=365)

    def validate_scopes(self, value):
        if len(set(value)) != len(value):
            raise ValidationError("Choose distinct Testing permissions.")
        return sorted(value)


class ConfirmInput(_StrictInput):
    confirm_id = serializers.UUIDField()


INPUT = {
    "sources": SourceInput,
    "destinations": DestinationInput,
    "routes": RouteInput,
    "keys": KeyInput,
}


def destination_context(project, destination_id):
    return f"testing-workspace:{project.account_id}:{project.pk}:destination:{destination_id}"


@sensitive_variables("raw")
def _new_signing_secret(project, destination):
    # Standard Webhooks uses an independently random base64 key. The same
    # string can never be imported from a Production destination.
    import base64

    raw = "whsec_" + (
        base64.b64encode(secrets.token_bytes(32)).decode("ascii")
        if destination.signing_protocol == "standard"
        else secrets.token_hex(32)
    )
    try:
        destination.signing_ciphertext = encrypt_secret(
            raw, destination_context(project, destination.pk)
        )
    except ImproperlyConfigured:
        raise TestingCredentialUnavailable from None
    return raw


@sensitive_variables("raw")
def _new_key(project, fields):
    raw = "whtest_" + secrets.token_hex(32)
    key = TestingWorkspaceAPIKey.objects.create(
        project=project,
        name=fields["name"],
        scopes=fields["scopes"],
        expires_at=timezone.now() + timedelta(days=fields["expires_days"]),
        key_hash=hashlib.sha256(raw.encode()).hexdigest(),
        masked_key=raw[:15] + "…" + raw[-4:],
    )
    return key, raw


def _metadata(row, kind):
    common = {"id": row.pk, "project_id": row.project_id, "environment": "testing"}
    if kind != "routes":
        common["name"] = row.name
    if kind == "keys":
        return {
            **common,
            "masked_key": row.masked_key,
            "scopes": row.scopes,
            "expires_at": row.expires_at,
            "revoked_at": row.revoked_at,
        }
    common.update(is_active=row.is_active, updated_at=row.updated_at)
    if kind == "sources":
        return {**common, "provider": row.provider}
    if kind == "destinations":
        return {**common, "url": row.url, "signing_protocol": row.signing_protocol}
    return {
        **common,
        "source_id": row.source_id,
        "destination_id": row.destination_id,
        "event_pattern": row.event_pattern,
        "is_source_default": row.is_source_default,
        "conditions": row.conditions,
        "payload_format": row.payload_format,
        "field_map": row.field_map,
    }


def _resource(project, kind, resource_id):
    row = (
        MODELS[kind]
        .objects.select_for_update()
        .filter(
            project=project,
            pk=resource_id,
        )
        .first()
    )
    if row is None:
        raise NotFound()
    return row


def _plain_forwarding(attrs):
    return (
        attrs["event_pattern"] == "*" and not attrs["conditions"]
        and attrs["payload_format"] == "envelope" and not attrs["field_map"]
    )


def _route_fields(project, attrs, row=None):
    if (
        not TestingWorkspaceSource.objects.filter(
            project=project,
            pk=attrs["source_id"],
        ).exists()
        or not TestingWorkspaceDestination.objects.filter(
            project=project,
            pk=attrs["destination_id"],
        ).exists()
    ):
        raise NotFound("Testing route resources do not belong to this project.")
    requested = attrs.pop("source_default", None)
    if row is None:
        default = requested is True
    else:
        default = (
            row.is_source_default and requested is not False and _plain_forwarding(attrs)
            and attrs["source_id"] == row.source_id
            and attrs["destination_id"] == row.destination_id
        )
        if requested is True and not default:
            raise ValidationError("Create a separate unfiltered source-default path.")
    if default and TestingWorkspaceRoute.objects.filter(
        project=project, source_id=attrs["source_id"], is_source_default=True,
    ).exclude(pk=row.pk if row is not None else None).exists():
        raise ValidationError("This Testing source already has a default forwarding path.")
    attrs["is_source_default"] = default
    return attrs


def _input(kind, request):
    form = INPUT[kind](data=request.data)
    form.is_valid(raise_exception=True)
    return form.validated_data


def _authorize(request, workspace_id, project_id, kind=None, *, write=False):
    if kind is not None and kind not in MODELS:
        raise NotFound()
    roles = (MANAGERS if kind == "keys" else SIMULATORS) if write else None
    workspace, role = _workspace(request, workspace_id, roles)
    return _project(workspace, project_id), role


def _active_filter(kind, now):
    if kind == "keys":
        return Q(revoked_at__isnull=True, expires_at__gt=now)
    if kind == "routes":
        return Q(is_active=True, is_source_default=False)
    return Q(is_active=True)


def active_limit(kind, plan):
    # Source connections are not a commercial count allowance. A separate
    # bounded inventory still protects the synthetic store and response.
    if kind == "sources":
        return None
    return plan_resource_limits(*CAPACITY[kind])[plan]


def _active_slot(project, kind):
    limit = active_limit(kind, effective_resource_plan(project.account_id))
    rows = MODELS[kind].objects.filter(project=project).filter(_active_filter(kind, timezone.now()))
    return limit is None or rows.count() < limit


class TestingResourceInventoryView(TestingResourceView):
    @extend_schema(responses={200: dict})
    @transaction.atomic
    def get(self, request, workspace_id, project_id):
        project, role = _authorize(request, workspace_id, project_id)
        result = {
            "project_id": project.pk,
            "account_id": project.account_id,
            "environment": "testing",
            "providers": PROVIDERS,
            "key_scopes": SCOPE_OPTIONS,
            "can_manage": role in SIMULATORS,
            "can_manage_keys": (
                role in MANAGERS and effective_resource_plan(project.account_id) != "free"
            ),
            "connection_count_policy": {
                "unlimited": True, "commercial_limit": None,
                "default_forwarding": True, "simulation_only": True,
            },
        }
        # Report exactly the effective capacity plan and predicates used for
        # admission, scoped to this Testing project; never count Production.
        plan = effective_resource_plan(project.account_id)
        now = timezone.now()
        capacity = {}
        for kind, model in MODELS.items():
            scoped = model.objects.filter(project=project)
            rows = scoped.order_by("id")[: LIMITS[kind]]
            result[kind] = [_metadata(row, kind) for row in rows]
            capacity[kind] = {
                **scoped.aggregate(
                    total=Count("pk"), active=Count("pk", filter=_active_filter(kind, now)),
                ),
                "active_limit": active_limit(kind, plan),
                "inventory_limit": LIMITS[kind],
            }
        capacity["sources"]["active_limit_unlimited"] = True
        capacity["routes"]["default_forwarding_active"] = TestingWorkspaceRoute.objects.filter(
            project=project, is_source_default=True, is_active=True,
        ).count()
        capacity["routes"]["custom_inventory_limit"] = CUSTOM_ROUTE_INVENTORY_LIMIT
        result["resource_capacity"] = {"plan": plan, "resources": capacity}
        return Response(result)


class TestingResourceCreateView(TestingResourceView):
    @extend_schema(request=dict, responses={201: dict, 409: dict})
    @transaction.atomic
    @sensitive_variables("secret")
    def post(self, request, workspace_id, project_id, kind):
        project, _ = _authorize(request, workspace_id, project_id, kind, write=True)
        if kind == "keys" and effective_resource_plan(project.account_id) == "free":
            raise PermissionDenied("Testing API credential access requires a paid plan.")
        fields = _input(kind, request)
        rows = MODELS[kind].objects.filter(project=project)
        if kind == "routes":
            fields = _route_fields(project, fields)
        default = kind == "routes" and fields["is_source_default"]
        custom_inventory_full = (
            kind == "routes" and not default
            and rows.filter(is_source_default=False).count() >= CUSTOM_ROUTE_INVENTORY_LIMIT
        )
        if rows.count() >= LIMITS[kind] or custom_inventory_full or (
            not default and (kind == "keys" or fields["is_active"])
            and not _active_slot(project, kind)
        ):
            return Response({"detail": "Testing resource limit reached."}, status=409)
        if kind in ("sources", "destinations") and rows.filter(name=fields["name"]).exists():
            return Response({"detail": "Testing resource name already exists."}, status=409)
        secret = None
        if kind == "keys":
            row, secret = _new_key(project, fields)
        elif kind == "routes":
            row = rows.create(project=project, **fields)
        elif kind == "destinations":
            row = TestingWorkspaceDestination(project=project, **fields)
            secret = _new_signing_secret(project, row)
            row.save()
        else:
            row = rows.create(project=project, **fields)
        return Response(
            {"resource": _metadata(row, kind), **({"secret": secret} if secret else {})}, status=201
        )


class TestingResourceDetailView(TestingResourceView):
    @extend_schema(request=dict, responses={200: dict, 409: dict})
    @transaction.atomic
    def patch(self, request, workspace_id, project_id, kind, resource_id):
        project, _ = _authorize(request, workspace_id, project_id, kind, write=True)
        row = _resource(project, kind, resource_id)
        if kind == "keys":
            raise PermissionDenied("Testing keys must be rotated or revoked.")
        fields = _input(kind, request)
        if kind == "routes":
            fields = _route_fields(project, fields, row=row)
        default = kind == "routes" and fields["is_source_default"]
        converts_default = kind == "routes" and row.is_source_default and not default
        if converts_default and TestingWorkspaceRoute.objects.filter(
            project=project, is_source_default=False,
        ).count() >= CUSTOM_ROUTE_INVENTORY_LIMIT:
            return Response({"detail": "Testing custom rule inventory limit reached."}, status=409)
        if fields["is_active"] and not default and (
            not row.is_active or converts_default
        ) and not _active_slot(project, kind):
            return Response({"detail": "Testing active resource limit reached."}, status=409)
        if (
            kind in ("sources", "destinations")
            and MODELS[kind]
            .objects.filter(
                project=project,
                name=fields["name"],
            )
            .exclude(pk=row.pk)
            .exists()
        ):
            return Response({"detail": "Testing resource name already exists."}, status=409)
        if kind == "destinations" and fields["signing_protocol"] != row.signing_protocol:
            raise ValidationError(
                "Rotate the certificate-free Testing signing key to change protocol."
            )
        for attr, value in fields.items():
            setattr(row, attr, value)
        row.save()
        return Response({"resource": _metadata(row, kind)})

    @extend_schema(request=ConfirmInput, responses={204: None, 200: dict})
    @transaction.atomic
    def delete(self, request, workspace_id, project_id, kind, resource_id):
        project, _ = _authorize(request, workspace_id, project_id, kind, write=True)
        form = ConfirmInput(data=request.data)
        form.is_valid(raise_exception=True)
        if form.validated_data["confirm_id"] != resource_id:
            raise ValidationError("Confirm the exact Testing resource.")
        row = _resource(project, kind, resource_id)
        if kind == "keys" and row.revoked_at is None:
            row.revoked_at = timezone.now()
            row.save(update_fields=["revoked_at"])
            return Response({"resource": _metadata(row, kind)})
        row.delete()
        return Response(status=204)


class TestingRotateInput(ConfirmInput):
    signing_protocol = serializers.ChoiceField(choices=("legacy", "standard"), required=False)


class TestingResourceRotateView(TestingResourceView):
    @extend_schema(request=TestingRotateInput, responses={200: dict, 201: dict, 409: dict})
    @transaction.atomic
    @sensitive_variables("raw")
    def post(self, request, workspace_id, project_id, kind, resource_id):
        project, _ = _authorize(request, workspace_id, project_id, kind, write=True)
        form = TestingRotateInput(data=request.data)
        form.is_valid(raise_exception=True)
        if form.validated_data["confirm_id"] != resource_id or kind not in ("keys", "destinations"):
            raise ValidationError("Confirm the exact rotatable Testing resource.")
        row = _resource(project, kind, resource_id)
        if kind == "destinations":
            row.signing_protocol = form.validated_data.get("signing_protocol", row.signing_protocol)
            raw = _new_signing_secret(project, row)
            row.save(update_fields=["signing_protocol", "signing_ciphertext", "updated_at"])
            return Response({"resource": _metadata(row, kind), "secret": raw})
        if effective_resource_plan(project.account_id) == "free":
            raise PermissionDenied("Testing API credential access requires a paid plan.")
        if "signing_protocol" in form.validated_data:
            raise ValidationError("Testing API keys do not have a signing protocol.")
        now = timezone.now()
        if row.revoked_at is not None or row.expires_at <= now:
            raise ValidationError("Testing API key is unavailable.")
        if TestingWorkspaceAPIKey.objects.filter(project=project).count() >= LIMITS[kind]:
            return Response({"detail": "Delete a revoked Testing key first."}, status=409)
        row.revoked_at = now
        row.save(update_fields=["revoked_at"])
        raw = "whtest_" + secrets.token_hex(32)
        replacement = TestingWorkspaceAPIKey.objects.create(
            project=project,
            name=row.name,
            scopes=row.scopes,
            expires_at=row.expires_at,
            key_hash=hashlib.sha256(raw.encode()).hexdigest(),
            masked_key=raw[:15] + "…" + raw[-4:],
        )
        return Response({"resource": _metadata(replacement, kind), "secret": raw}, status=201)
