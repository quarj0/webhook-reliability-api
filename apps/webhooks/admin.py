from django.contrib import admin

from .models import DeliveryAttempt, Endpoint, Event


@admin.register(Endpoint)
class EndpointAdmin(admin.ModelAdmin):
    list_display = ("name", "url", "is_active", "created_at")
    list_filter = ("is_active",)
    search_fields = ("name", "url")
    readonly_fields = ("id", "signing_secret", "created_at", "updated_at")


class DeliveryAttemptInline(admin.TabularInline):
    model = DeliveryAttempt
    extra = 0
    can_delete = False
    readonly_fields = (
        "attempt_number",
        "status_code",
        "duration_ms",
        "response_body",
        "error",
        "created_at",
    )


@admin.register(Event)
class EventAdmin(admin.ModelAdmin):
    list_display = ("event_type", "endpoint", "status", "attempt_count", "created_at")
    list_filter = ("status", "event_type")
    search_fields = ("id", "event_type", "idempotency_key")
    readonly_fields = (
        "id",
        "status",
        "attempt_count",
        "last_error",
        "next_attempt_at",
        "created_at",
        "delivered_at",
    )
    inlines = [DeliveryAttemptInline]


@admin.register(DeliveryAttempt)
class DeliveryAttemptAdmin(admin.ModelAdmin):
    list_display = ("event", "attempt_number", "status_code", "duration_ms", "created_at")
    readonly_fields = (
        "event",
        "attempt_number",
        "status_code",
        "duration_ms",
        "response_body",
        "error",
        "created_at",
    )
