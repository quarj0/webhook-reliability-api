from django.contrib import admin

from .models import EventRoute, IncomingDelivery, IncomingMessage, IncomingSource, ReferenceBinding


@admin.register(IncomingSource)
class IncomingSourceAdmin(admin.ModelAdmin):
    list_display = ("name", "project", "provider", "routing", "is_active", "created_at")
    search_fields = ("name", "project__name")
    readonly_fields = ("id", "created_at", "updated_at")
    exclude = ("signing_secret",)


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
    readonly_fields = (\n        "source", "external_id", "event_type", "reference",\n        "content_hash", "route_count", "created_at",\n    )
    exclude = ("payload",)


@admin.register(IncomingDelivery)
class IncomingDeliveryAdmin(admin.ModelAdmin):
    list_display = ("message", "event")
