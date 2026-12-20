"""Supervisor decisions on flagged refunds; provider state stays authoritative."""

from django.conf import settings
from django.db import transaction
from django.db.models import OuterRef, Subquery
from django.shortcuts import get_object_or_404
from rest_framework import serializers
from rest_framework.exceptions import APIException
from rest_framework.response import Response

from apps.controlplane.models import BillingRefund
from apps.support.api import redact_stored_text, safe_text
from apps.webhooks.models import Project

from .desk import StaffOpsView, audit
from .models import OpsRefundReview
from .redesign_operations import ExactInput, _input, _supervisor


class BillingUnavailable(APIException):
    status_code = 503
    default_detail = "Billing report is unavailable."


def flagged_refunds():
    excluded = settings.HOOKSTRIDE_OPS_TEST_WORKSPACE_IDS
    if excluded is None:
        raise BillingUnavailable
    return BillingRefund.objects.filter(
        requires_review=True,
        currency="GHS",
        billing_record__subscription__project__environment=Project.Environment.PRODUCTION,
    ).exclude(billing_record__subscription__project__account_id__in=excluded)


def with_latest_review(refunds):
    latest = OpsRefundReview.objects.filter(refund_id=OuterRef("pk")).order_by("-version")
    return refunds.annotate(
        review_version=Subquery(latest.values("version")[:1]),
        review_provider_updated_at=Subquery(latest.values("provider_updated_at")[:1]),
        review_status=Subquery(latest.values("decision")[:1]),
        review_note=Subquery(latest.values("note")[:1]),
        review_updated_at=Subquery(latest.values("created_at")[:1]),
    )


def review_projection(row):
    current = row["review_provider_updated_at"] == row["updated_at"]
    return {
        "status": row["review_status"] if current else "flagged",
        "note": redact_stored_text(row["review_note"]) if current else None,
        "updatedAt": row["review_updated_at"] if current else row["updated_at"],
        "providerUpdatedAt": row["updated_at"],
        "version": row["review_version"] or 0,
    }


class RefundDecision(ExactInput):
    status = serializers.ChoiceField(choices=OpsRefundReview.Decision.values)
    note = serializers.CharField(max_length=500)
    version = serializers.IntegerField(min_value=0, max_value=2147483646)
    providerUpdatedAt = serializers.DateTimeField()


class OpsRefundReviewView(StaffOpsView):
    def post(self, request, refund_id):
        _supervisor(request)
        data = _input(RefundDecision, request)
        note = safe_text(data["note"])
        with transaction.atomic():
            refund = get_object_or_404(
                flagged_refunds().select_for_update(of=("self",)), pk=refund_id,
            )
            latest = refund.ops_reviews.order_by("-version").first()
            version = latest.version if latest else 0
            if (
                refund.updated_at == data["providerUpdatedAt"]
                and latest and latest.provider_updated_at == refund.updated_at
                and version == data["version"] + 1
                and latest.actor_id == request.user.pk
                and latest.decision == data["status"] and latest.note == note
            ):
                review = latest
            elif refund.updated_at != data["providerUpdatedAt"] or version != data["version"]:
                return Response({"detail": "Refund changed. Refresh and review again."}, status=409)
            else:
                review = OpsRefundReview.objects.create(
                    refund=refund,
                    version=version + 1,
                    provider_updated_at=refund.updated_at,
                    decision=data["status"],
                    note=note,
                    actor_id=request.user.pk,
                )
                audit(request.user, refund, f"billing.refund.{review.decision}")
        return Response({
            "ref": str(refund.pk),
            "providerStatus": refund.status,
            "providerUpdatedAt": refund.updated_at,
            "status": review.decision,
            "note": redact_stored_text(review.note),
            "updatedAt": review.created_at,
            "version": review.version,
            "executesRefund": False,
        })
