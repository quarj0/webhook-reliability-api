"""Credential profile validation for the deliberately dormant bearer source path."""

import base64
import hashlib
import re

from django.db import connection, transaction

_TELEGRAM = re.compile(r"[A-Za-z0-9_-]{16,256}", flags=re.ASCII)


def bearer_credential_profile(provider, credential):
    """Return the exact protocol profile, never a secret or reusable hash.

    This mirrors the Go request verifier. A profile is only syntax evidence;
    it does not establish ownership, edge readiness or a financial grant.
    """
    if not isinstance(credential, str):
        return None
    if provider == "telegram":
        return "telegram-secret-token-v1" if _TELEGRAM.fullmatch(credential) else None
    if provider != "chargebee" or not credential.startswith("Basic "):
        return None
    if len(credential) > 1024:
        return None
    try:
        encoded = credential[6:].encode("ascii")
        decoded = base64.b64decode(encoded, validate=True)
        text = decoded.decode("utf-8")
    except ValueError:
        return None
    username, separator, password = text.partition(":")
    if (
        not separator
        or not username
        or not password
        or any(ord(char) < 32 or ord(char) == 127 for char in text)
        or base64.b64encode(decoded) != encoded
    ):
        return None
    return "chargebee-basic-v1"


@transaction.atomic
def attest_bearer_source_profile(source_id):
    """Validate and attest one source under the same workspace lock.

    Installation/operational commissioning is deliberately separate. Legacy
    source setup is never relabelled or failed just because the dormant
    versioned proof function is absent.
    """
    from apps.ingress.models import IncomingSource

    if connection.vendor != "postgresql":
        return False
    scope = IncomingSource.objects.filter(pk=source_id).values(
        "project_id", "project__account_id",
    ).first()
    if scope is None:
        return False
    workspace_id = scope["project__account_id"]
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT to_regprocedure("
            "'hookstride_data.attest_versioned_bearer_source_profile("
            "uuid,uuid,uuid,text,text,timestamp with time zone,bytea)')",
        )
        signature = cursor.fetchone()[0]
        if signature is None:
            return False
        cursor.execute(
            "SELECT has_function_privilege(session_user,%s::regprocedure::oid,'EXECUTE')",
            (signature,),
        )
        if cursor.fetchone() != (True,):
            return False
        cursor.execute(
            "SELECT pg_try_advisory_xact_lock(hashtextextended('hookstride-go-escrow:'||%s,0))",
            (str(workspace_id),),
        )
        if cursor.fetchone() != (True,):
            return False
    source = IncomingSource.objects.select_for_update(nowait=True).filter(
        pk=source_id, project_id=scope["project_id"],
        project__account_id=workspace_id, project__environment="production",
        project__is_active=True, project__account__is_active=True,
        go_managed=True, routing="rules", reference_path="",
    ).first()
    if source is None or source.provider not in {"telegram", "chargebee"}:
        return False
    try:
        profile = bearer_credential_profile(source.provider, source.get_signing_secret())
    except (TypeError, ValueError):
        return False
    if profile is None:
        return False
    digest = hashlib.sha256(source.signing_secret.encode("utf-8")).digest()
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT hookstride_data.attest_versioned_bearer_source_profile(%s,%s,%s,%s,%s,%s,%s)",
            (source.pk, source.project_id, workspace_id, source.provider,
             profile, source.updated_at, digest),
        )
        return cursor.fetchone() == (True,)


def attest_saved_bearer_source(source):
    """A saved source's actual credential must be profiled before versioned use."""
    if source.provider not in {"telegram", "chargebee"} or connection.vendor != "postgresql":
        return True
    from apps.ingress.models import IncomingSource

    workspace_id = IncomingSource.objects.filter(
        pk=source.pk, is_active=True, project__environment="production", project__is_active=True,
    ).values_list("project__account_id", flat=True).first()
    if workspace_id is None:
        return True
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT to_regprocedure("
            "'hookstride_data.versioned_workspace_source_admission_fenced(uuid)')",
        )
        signature = cursor.fetchone()[0]
        if signature is None:
            return True
        cursor.execute(
            "SELECT has_function_privilege(session_user,%s::regprocedure::oid,'EXECUTE')",
            (signature,),
        )
        if cursor.fetchone() != (True,):
            return True  # Installed deferred source guard still fails closed.
        cursor.execute(
            "SELECT hookstride_data.versioned_workspace_source_admission_fenced(%s)",
            (workspace_id,),
        )
        fenced = cursor.fetchone() == (True,)
    attested = attest_bearer_source_profile(source.pk)
    return attested or not fenced
