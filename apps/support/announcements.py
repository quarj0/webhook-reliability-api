"""Authenticated customer communications, independent of the status page."""

from django.utils import timezone
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.controlplane.authentication import ControlPlaneTokenAuthentication

from .api import bucket, redact_stored_text
from .models import SupportAnnouncement


def active_announcements():
    now = timezone.now()
    return SupportAnnouncement.objects.filter(
        withdrawn_at__isnull=True, published_at__lte=now, expires_at__gt=now,
    ).order_by("-published_at", "-pk")


def customer_row(item):
    return {
        "id": str(item.pk), "title": redact_stored_text(item.title),
        "message": redact_stored_text(item.message),
        "published_at": item.published_at, "expires_at": item.expires_at,
    }


class CustomerAnnouncementsView(APIView):
    authentication_classes = [ControlPlaneTokenAuthentication]
    permission_classes = [IsAuthenticated]
    schema = None

    def finalize_response(self, request, response, *args, **kwargs):
        response = super().finalize_response(request, response, *args, **kwargs)
        response["Cache-Control"] = "private, no-store"
        return response

    def get(self, request):
        bucket(request, purpose="customer-announcements", limit=60, window=60)
        return Response({
            "announcements": [customer_row(item) for item in active_announcements()[:5]],
        })
