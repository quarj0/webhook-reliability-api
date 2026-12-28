"""Source shape is an operational compatibility boundary, not a plan quota."""

from django.db import connection
from django.db.models import Q
from rest_framework.exceptions import APIException, ValidationError

from apps.billing.models import (
    CustomCheckoutQuote,
    CustomWorkspacePeriod,
    EventPlanCheckoutQuote,
    EventPlanFreePeriod,
    EventPlanPurchase,
)


def _source_history(workspace_id):
    return (
        EventPlanFreePeriod.objects.filter(workspace_id=workspace_id).exists()
        or EventPlanPurchase.objects.filter(workspace_id=workspace_id).filter(
            Q(activated_at__isnull=False) | Q(revoked_at__isnull=True),
        ).exists()
        or CustomWorkspacePeriod.objects.filter(workspace_id=workspace_id).filter(
            Q(starts_at__isnull=False) | Q(revoked_at__isnull=True),
        ).exists()
        or EventPlanCheckoutQuote.objects.filter(
            workspace_id=workspace_id,intent__charge__status__in=("pending","unverified"),
        ).exists()
        or CustomCheckoutQuote.objects.filter(
            workspace_id=workspace_id,intent__charge__status__in=("pending","unverified"),
        ).exists()
    )


def require_versioned_source_shape(project, provider, go_managed, routing, reference_path):
    if project.environment != "production":
        return
    if connection.vendor != "postgresql":
        return
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT to_regprocedure("
            "'hookstride_data.versioned_billing_source_change_allowed(uuid,text,boolean,text,text)')",
        )
        installed = cursor.fetchone()[0] is not None
        if installed:
            cursor.execute(
                "SELECT hookstride_data.versioned_billing_source_change_allowed(%s,%s,%s,%s,%s)",
                (project.pk, provider, go_managed, routing, reference_path),
            )
            if cursor.fetchone() != (True,):
                raise ValidationError({
                    "provider": "This source shape is not currently available for metered intake.",
                })
            return
    if _source_history(project.account_id):
        raise APIException("Current source compatibility authority is unavailable.")


def versioned_native_setup_catalog(project, providers):
    """Keep legacy inventory unchanged; report unsupported new-meter shapes."""
    if project.environment != "production" or connection.vendor != "postgresql":
        return None
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT to_regprocedure("
            "'hookstride_data.versioned_workspace_source_admission_fenced(uuid)')",
        )
        if cursor.fetchone()[0] is None:
            return {
                "available": [], "unavailable": list(providers),
                "reason": "source_compatibility_authority_unavailable",
            } if _source_history(project.account_id) else None
        cursor.execute(
            "SELECT hookstride_data.versioned_workspace_source_admission_fenced(%s)",
            (project.account_id,),
        )
        if cursor.fetchone() != (True,):
            return None
        cursor.execute(
            """SELECT provider,
                      hookstride_data.versioned_billing_source_shape_supported(
                          provider,true,'rules','')
               FROM unnest(%s::text[]) provider""",
            (list(providers),),
        )
        rows = cursor.fetchall()
    available = {provider for provider, allowed in rows if allowed is True}
    return {
        "available": [provider for provider in providers if provider in available],
        "unavailable": [provider for provider in providers if provider not in available],
        "reason": "verified_metered_source_shape_required",
    }
