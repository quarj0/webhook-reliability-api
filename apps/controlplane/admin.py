from django.contrib import admin

from .models import (
    AccountMembership,
    ControlToken,
    ExternalConsumerIdentity,
    ProjectSubscription,
    SubscriptionEvent,
)


@admin.register(AccountMembership)
class AccountMembershipAdmin(admin.ModelAdmin):
    list_display = ("user", "account", "role", "is_active", "created_at")
    list_filter = ("role", "is_active")
    search_fields = ("user__username", "user__email", "account__name", "account__slug")
    readonly_fields = ("id", "created_at", "updated_at")


@admin.action(description="Revoke selected control-plane tokens")
def revoke_control_tokens(modeladmin, request, queryset):
    for token in queryset.filter(is_active=True):
        token.revoke()


@admin.register(ControlToken)
class ControlTokenAdmin(admin.ModelAdmin):
    list_display = (
        "user",
        "name",
        "masked_token",
        "is_active",
        "expires_at",
        "created_at",
    )
    list_filter = ("is_active",)
    search_fields = ("user__username", "user__email", "name", "prefix")
    readonly_fields = (
        "id",
        "prefix",
        "last_four",
        "last_used_at",
        "revoked_at",
        "created_at",
    )
    exclude = ("token_hash",)
    actions = [revoke_control_tokens]

    def has_add_permission(self, request):
        return False


@admin.register(ProjectSubscription)
class ProjectSubscriptionAdmin(admin.ModelAdmin):
    list_display = ("project", "provider", "plan_code", "status", "updated_at")
    list_filter = ("provider", "status", "plan_code")
    search_fields = (
        "project__name",
        "project__account__name",
        "external_customer_id",
        "external_subscription_id",
    )
    readonly_fields = ("id", "created_at", "updated_at")


@admin.register(SubscriptionEvent)
class SubscriptionEventAdmin(admin.ModelAdmin):
    list_display = ("subscription", "event_type", "created_at")
    list_filter = ("event_type",)
    search_fields = ("subscription__project__name", "event_type")
    readonly_fields = ("id", "subscription", "event_type", "payload", "created_at")

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(ExternalConsumerIdentity)
class ExternalConsumerIdentityAdmin(admin.ModelAdmin):
    list_display = ("provider", "external_id", "project", "last_seen_at", "created_at")
    list_filter = ("provider",)
    search_fields = ("external_id", "project__name", "project__account__name")
    readonly_fields = (
        "id",
        "provider",
        "external_id",
        "project",
        "metadata",
        "last_seen_at",
        "created_at",
    )

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
