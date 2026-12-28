"""Dormant same-database delegated control authority, not an activated route.

The old split-database bridge holds source row locks across HTTP. A versioned
same-DB bridge instead signs a short-lived command from the actual interactive
session and ends its source transaction before the private Go transaction
rechecks those exact identities and commits the event and credit debit.
"""

import base64
import json
import time
from hashlib import sha256
from uuid import UUID

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from django.conf import settings
from django.db import DatabaseError, connection, transaction
from rest_framework.exceptions import AuthenticationFailed, PermissionDenied

from apps.controlplane.access import get_project_membership, require_role
from apps.controlplane.authentication import ControlPlaneTokenAuthentication
from apps.controlplane.models import AccountMembership, ControlToken, UserPublicIdentity
from apps.events.go_dashboard_replay import locked_replay_project, reserve_selection
from apps.webhooks.models import Endpoint, Project

DOMAIN = b"hookstride:versioned-control-command:v1\x00"
CONTRACT = "hookstride.versioned-control.v1"
ACTIONS = frozenset({"studio", "quick", "replay", "bulk_replay",
                     "studio_capability", "replay_capability"})


def signer():
    """Distinct from legacy Studio, replay credentials and all public API keys."""
    root = settings.SECRET_KEY.encode()
    if len(root) < 50:
        raise ValueError("Strong deployment secret required.")
    seed = HKDF(
        algorithm=hashes.SHA256(), length=32, salt=None,
        info=b"hookstride:versioned-control:ed25519:v1",
    ).derive(root)
    key = Ed25519PrivateKey.from_private_bytes(seed)
    return sha256(key.public_key().public_bytes_raw()).hexdigest(), key


def _canonical(value):
    return json.dumps(
        value, separators=(",", ":"), ensure_ascii=True, sort_keys=True,
    ).encode("ascii")


def prepare_command(
    request, project_id, *, action, request_id, destination_id=None,
    event_type=None, payload_json=None, source_event_id=None, source_event_ids=None,
):
    """Construct the credential-free signed envelope; no event or network action.

    Sign under real source locks and return only after that transaction
    closes. The future private Go call must not occur under source locks.
    """
    if connection.in_atomic_block:
        raise PermissionDenied("Versioned control command requires an unlocked source request.")
    if action not in ACTIONS:
        raise PermissionDenied("Unsupported control operation.")
    try:
        with transaction.atomic():
            return _prepare_locked(
                request,project_id,action=action,request_id=request_id,destination_id=destination_id,
                event_type=event_type,payload_json=payload_json,source_event_id=source_event_id,
                source_event_ids=source_event_ids,
            )
    except DatabaseError:
        raise PermissionDenied("Current versioned project authority is unavailable.") from None


def _prepare_locked(request,project_id,*,action,request_id,destination_id,event_type,payload_json,
                    source_event_id,source_event_ids):
    auth = ControlPlaneTokenAuthentication().authenticate(request, touch_last_used=False)
    if (
        auth is None or auth[0].pk != request.user.pk
        or auth[1].pk != getattr(request.auth, "pk", None)
    ):
        raise AuthenticationFailed("The dashboard session changed.")
    user, token = auth
    if (
        not isinstance(token, ControlToken) or token.name != "Dashboard session"
        or token.purpose != "" or not token.is_usable()
    ):
        raise PermissionDenied("An interactive dashboard session is required.")
    original, original_member = get_project_membership(user, project_id)
    require_role(original_member, AccountMembership.Role.DEVELOPER)
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT pg_try_advisory_xact_lock(hashtextextended(%s,0))",
            (f"hookstride-go-escrow:{original.account_id}",),
        )
        if cursor.fetchone() != (True,):
            raise PermissionDenied("Current versioned project authority is busy.")
    project = locked_replay_project(request, project_id)
    if project.account_id != original.account_id:
        raise AuthenticationFailed("The dashboard project changed.")
    current, member = get_project_membership(user, project_id)
    if current.pk != project.pk or current.account_id != project.account_id:
        raise AuthenticationFailed("The dashboard project changed.")
    require_role(member, AccountMembership.Role.DEVELOPER)
    if project.environment != Project.Environment.PRODUCTION or not project.django_admission_epoch:
        raise PermissionDenied("Current Production project authority is required.")
    if (
        token.login_method == ControlToken.LoginMethod.SAML
        and getattr(token, "saml_account_id", None) != project.account_id
    ):
        raise PermissionDenied("Outside the workspace session.")
    actor = UserPublicIdentity.objects.filter(user_id=user.pk).values_list(
        "public_id", flat=True,
    ).first()
    if actor is None:
        raise AuthenticationFailed("Current public account identity is unavailable.")
    command = {
        "contract": CONTRACT, "action": action, "actor": str(actor),
        "session": str(token.pk), "membership": str(member.pk), "role": member.role,
        "project": str(project.pk), "workspace": str(project.account_id),
        "handoff": str(project.django_admission_epoch),
        "request_id": str(UUID(str(request_id))), "issued_at": int(time.time()),
        "mfa_mode": "deferred" if token.dashboard_without_mfa else "regular",
    }
    command["expires_at"] = command["issued_at"] + 15
    with connection.cursor() as cursor:
        cursor.execute(
            """SELECT p.versioned_billing_target_id,p.config_generation,pin.runtime_manifest_digest
               FROM hookstride_data.projects p
               JOIN hookstride_data.versioned_billing_connection_pin pin
                 ON pin.singleton AND pin.target_id=p.versioned_billing_target_id
               WHERE p.id=%s AND p.versioned_delivery_target_id=pin.target_id
                 AND p.delivery_authority_handoff_epoch=%s
               FOR SHARE OF p,pin NOWAIT""",
            (project.pk, project.django_admission_epoch),
        )
        descriptor = cursor.fetchone()
        if descriptor is None:
            raise PermissionDenied("Current versioned project authority is unavailable.")
        target, generation, manifest = descriptor
        cursor.execute(
            "SELECT hookstride_data.versioned_private_control_scope("
            "%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
            (actor,token.pk,member.pk,project.account_id,project.pk,project.django_admission_epoch,
             generation,member.role,action,command["expires_at"],token.dashboard_without_mfa),
        )
        if cursor.fetchone() != (generation,):
            raise PermissionDenied("Current versioned project authority is unavailable.")
    command.update(target=str(target), manifest=manifest, generation=generation)
    if action in {"studio", "quick", "studio_capability"}:
        endpoint = Endpoint.objects.select_for_update(nowait=True).filter(
            pk=destination_id, project=project, is_active=True,
            transport=Endpoint.Transport.HTTP,
        ).first()
        if endpoint is None or source_event_id is not None or source_event_ids is not None:
            raise PermissionDenied("Current HTTP destination authority is required.")
        if action == "studio_capability":
            if event_type is not None or payload_json is not None:
                raise ValueError("A capability command does not contain event data.")
            command["destination"] = str(endpoint.pk)
        else:
            if action == "quick":
                event_type, payload_json = "webhook.test", '{"source":"destination_setup"}'
            if (
                not isinstance(event_type, str) or not 1 <= len(event_type) <= 160
                or not event_type.strip() or any(not 32 <= ord(c) <= 126 for c in event_type)
                or not isinstance(payload_json, str)
                or not 1 <= len(payload_json.encode("utf-8")) <= 262144
            ):
                raise ValueError("Invalid server-owned event payload.")
            def reject_constant(value):
                raise ValueError("Nonstandard JSON constant.")

            json.loads(payload_json, parse_constant=reject_constant)
            command.update(destination=str(endpoint.pk), event_type=event_type,
                           payload_json=payload_json,
                           payload_sha256=sha256(payload_json.encode("utf-8")).hexdigest())
    else:
        if destination_id is not None or event_type is not None or payload_json is not None:
            raise ValueError("Replay must use retained server-owned payload.")
        if action == "replay_capability":
            if source_event_id is not None or source_event_ids is not None:
                raise ValueError("A capability command does not contain event IDs.")
        elif action == "bulk_replay":
            if source_event_id is not None or not isinstance(source_event_ids, (list, tuple)):
                raise ValueError("Bulk replay requires an exact source list.")
            sources = [str(UUID(str(value))) for value in source_event_ids]
            if not 1 <= len(sources) <= 25 or len(set(sources)) != len(sources):
                raise ValueError("Choose between 1 and 25 unique events.")
            command["source_events"] = sources
        else:
            if source_event_ids is not None:
                raise ValueError("Single replay requires one source.")
            command["source_event"] = str(UUID(str(source_event_id)))
    if action in {"replay", "bulk_replay"}:
        selection = (
            command["source_events"] if action == "bulk_replay" else [command["source_event"]]
        )
        reserve_selection(project, user, request_id, selection, bulk=action == "bulk_replay")
    body = _canonical(command)
    key_id, key = signer()
    signature = base64.urlsafe_b64encode(key.sign(DOMAIN + body)).decode("ascii").rstrip("=")
    return body, key_id, signature
