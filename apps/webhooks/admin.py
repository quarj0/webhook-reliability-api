from django.contrib import admin

from .models import (
    Account,
    APIKey,
    DeliveryAttempt,
    Endpoint,
    Event,
    Project,
    UsageMonthly,
)


@admin.register(Account)
class AccountAdmin(admin.ModelAdmin):
    list_display = ("name", "slug", "is_active", "created_at")
    list_filter = ("is_active",)
    search_fields = ("name", "slug")
    readonly_fields = ("id", "created_at", "updated_at")


@admin.register(Project)
class ProjectAdmin(admin.ModelAdmin):
    list_display = (
        "name",
        "account",
        "slug",
        "monthly_event_quota",
        "is_active",
        "created_at",
    )
    list_filter = ("is_active", "account")
    search_fields = ("name", "slug", "account__name")
    readonly_fields = ("id", "created_at", "updated_at")


@admin.action(description="Revoke selected API keys")
def revoke_api_keys(modeladmin, request, queryset):
    for api_key in queryset.filter(is_active=True):
        api_key.revoke()


@admin.register(APIKey)
class APIKeyAdmin(admin.ModelAdmin):
    list_display = (
        "name",
        "project",
        "masked_key",
        "is_active",
        "last_used_at",
        "created_at",
    )
    list_filter = ("is_active", "project__account")
    search_fields = ("name", "prefix", "project__name", "project__account__name")
    readonly_fields = (
        "id",
        "prefix",
        "last_four",
        "last_used_at",
        "revoked_at",
        "created_at",
    )
    exclude = ("key_hash",)
    actions = [revoke_api_keys]

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(Endpoint)
class EndpointAdmin(admin.ModelAdmin):
    list_display = ("name", "project", "url", "is_active", "created_at")
    list_filter = ("is_active", "project__account")
    search_fields = ("name", "url", "project__name", "project__account__name")
    readonly_fields = ("id", "created_at", "updated_at")
    exclude = (
        "signing_secret_legacy", "signing_secret_ciphertext", "standard_signing_secret_ciphertext",
    )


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

    def has_add_permission(self, request, obj=None):
        return False


@admin.register(Event)
class EventAdmin(admin.ModelAdmin):
    list_display = (
        "event_type",
        "endpoint",
        "status",
        "attempt_count",
        "created_at",
    )
    list_filter = ("status", "event_type", "endpoint__project__account")
    search_fields = ("id", "event_type", "idempotency_key", "endpoint__project__name")
    readonly_fields = (
        "id",
        "endpoint",
        "replayed_from",
        "event_type",
        "payload",
        "idempotency_key",
        "status",
        "attempt_count",
        "last_error",
        "next_attempt_at",
        "delivery_lease_id",
        "delivery_lease_until",
        "created_at",
        "delivered_at",
    )
    inlines = [DeliveryAttemptInline]

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(DeliveryAttempt)
class DeliveryAttemptAdmin(admin.ModelAdmin):
    list_display = (
        "event",
        "attempt_number",
        "status_code",
        "duration_ms",
        "created_at",
    )
    readonly_fields = (
        "event",
        "attempt_number",
        "status_code",
        "duration_ms",
        "response_body",
        "error",
        "created_at",
    )

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(UsageMonthly)
class UsageMonthlyAdmin(admin.ModelAdmin):
    list_display = (
        "project",
        "period_start",
        "events_ingested",
        "delivery_attempts",
        "events_delivered",
        "events_failed",
    )
    list_filter = ("period_start", "project__account")
    search_fields = ("project__name", "project__account__name")
    readonly_fields = (
        "project",
        "period_start",
        "events_ingested",
        "delivery_attempts",
        "events_delivered",
        "events_failed",
        "updated_at",
    )

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
