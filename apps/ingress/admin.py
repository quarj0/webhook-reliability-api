from django.contrib import admin

from .models import (
    EventRoute,
    IncomingDelivery,
    IncomingMessage,
    IncomingSource,
    ReferenceBinding,
)


@admin.register(IncomingSource)
class IncomingSourceAdmin(admin.ModelAdmin):
    list_display = ("name", "project", "provider", "routing", "is_active", "created_at")
    search_fields = ("name", "project__name")
    readonly_fields = ("id", "created_at", "updated_at")
    exclude = ("signing_secret",)

    def has_add_permission(self, request):
        # Provider secrets can only be provisioned through the one-time API.
        return False


@admin.register(EventRoute)
class EventRouteAdmin(admin.ModelAdmin):
    list_display = ("source", "endpoint", "event_pattern", "is_active")
    list_filter = ("is_active",)


@admin.register(ReferenceBinding)
class ReferenceBindingAdmin(admin.ModelAdmin):
    list_display = ("source", "reference", "endpoint")


@admin.register(IncomingMessage)
class IncomingMessageAdmin(admin.ModelAdmin):
    list_display = ("source", "event_type", "external_id", "route_count", "created_at")
    readonly_fields = (
        "source",
        "external_id",
        "event_type",
        "reference",
        "content_hash",
        "route_count",
        "created_at",
    )
    exclude = ("payload",)

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False


@admin.register(IncomingDelivery)
class IncomingDeliveryAdmin(admin.ModelAdmin):
    list_display = ("message", "event")

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False
