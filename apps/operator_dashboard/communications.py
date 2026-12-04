"""Supervised publication of customer notices, not incident monitoring."""

from datetime import timedelta

from django.db import transaction
from django.utils import timezone
from rest_framework import serializers
from rest_framework.exceptions import NotFound, PermissionDenied
from rest_framework.response import Response

from apps.support.announcements import customer_row
from apps.support.api import safe_text
from apps.support.models import SupportAnnouncement

from .desk import StaffOpsView, audit, page


class AnnouncementInput(serializers.Serializer):
    action = serializers.ChoiceField(choices=["publish", "withdraw"])
    title = serializers.CharField(max_length=120, required=False)
    message = serializers.CharField(max_length=1000, required=False)
    duration_days = serializers.IntegerField(min_value=1, max_value=30, required=False)
    announcement_id = serializers.UUIDField(required=False)

    def validate(self, data):
        required = (
            {"title", "message", "duration_days", "announcement_id"} if data["action"] == "publish"
            else {"announcement_id"}
        )
        if not required.issubset(data):
            raise serializers.ValidationError("Missing announcement fields.")
        return data


class AnnouncementsView(StaffOpsView):
    def get(self, request):
        rows, next_page = page(
            SupportAnnouncement.objects.order_by("-published_at", "-pk"), request
        )
        return Response({
            "announcements": [
                {**customer_row(item), "withdrawn_at": item.withdrawn_at} for item in rows
            ],
            "next_page": next_page, "can_publish": request.user.is_superuser,
        })

    def post(self, request):
        if not request.user.is_superuser:
            raise PermissionDenied("Only a supervisor may publish or withdraw notices.")
        serializer = AnnouncementInput(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        now = timezone.now()
        with transaction.atomic():
            if data["action"] == "publish":
                title, message = safe_text(data["title"]), safe_text(data["message"])
                duration = timedelta(days=data["duration_days"])
                item, created = SupportAnnouncement.objects.get_or_create(
                    pk=data["announcement_id"],
                    defaults={
                        "title": title, "message": message, "published_by": request.user,
                        "published_at": now, "expires_at": now + duration,
                    },
                )
                if not created and (
                    item.published_by_id != request.user.pk or item.title != title
                    or item.message != message or item.expires_at - item.published_at != duration
                ):
                    return Response({"detail": "Publication identifier already used."}, status=409)
                if created:
                    audit(request.user, item, "announcement.publish")
            else:
                item = SupportAnnouncement.objects.select_for_update().filter(
                    pk=data["announcement_id"],
                ).first()
                if not item:
                    raise NotFound("Announcement not found.")
                if item.withdrawn_at is None:
                    item.withdrawn_at = now
                    item.save(update_fields=["withdrawn_at"])
                    audit(request.user, item, "announcement.withdraw")
        return Response({**customer_row(item), "withdrawn_at": item.withdrawn_at})
