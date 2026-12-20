from django.conf import settings
from django.contrib import admin
from django.urls import path

from apps.billing.catalog_api import public_billing_catalog
from apps.controlplane import auth_views, billing, dashboard, mfa_views, workspace_views
from apps.operator_dashboard import desk as operator_desk
from apps.operator_dashboard.commercial import CommercialPolicyView
from apps.operator_dashboard.communications import AnnouncementsView
from apps.operator_dashboard.redesign_billing import OpsRefundReviewView
from apps.operator_dashboard.redesign_external_status import (
    OpsExternalStatusReportsView,
    OpsExternalStatusReportView,
)
from apps.operator_dashboard.redesign_operations import (
    OpsIncidentsView,
    OpsIncidentView,
    OpsMaintenanceDetailView,
    OpsMaintenanceView,
)
from apps.operator_dashboard.redesign_publication import OpsPublicStatusView
from apps.operator_dashboard.redesign_read import OpsBillingView, OpsDeliveryView, OpsWorkspacesView
from apps.operator_dashboard.redesign_runtime_holds import OpsDestinationHoldView
from apps.operator_dashboard.redesign_support import (
    OpsSupportReplyView,
    OpsSupportThreadView,
    OpsSupportView,
)
from apps.operator_dashboard.redesign_workspace_actions import OpsWorkspaceActionView
from apps.operator_dashboard.support_reports import SupportReportView
from apps.operator_dashboard.views import overview as operator_overview

from .control_urls import control_urlpatterns
from .docs import documentation
from .health import health, operational_status, readiness
from .legacy_webhook_urls import legacy_webhook_urlpatterns
from .public_pages import contact, home, how_it_works, privacy, support, terms

urlpatterns = [
    path(
        "internal/operator/incidents/<uuid:record_id>/publish/",
        OpsPublicStatusView.as_view(), {"kind": "incident"},
    ),
    path(
        "internal/operator/maintenance/<uuid:record_id>/publish/",
        OpsPublicStatusView.as_view(), {"kind": "maintenance"},
    ),
    path("internal/operator/overview/", operator_overview, name="operator-overview"),
    path("internal/operator/incidents/provider/", OpsExternalStatusReportsView.as_view()),
    path(
        "internal/operator/incidents/provider/<str:report_id>/",
        OpsExternalStatusReportView.as_view(),
    ),
    path("internal/operator/incidents/", OpsIncidentsView.as_view()),
    path("internal/operator/incidents/<uuid:incident_id>/", OpsIncidentView.as_view()),
    path("internal/operator/maintenance/", OpsMaintenanceView.as_view()),
    path(
        "internal/operator/maintenance/<uuid:maintenance_id>/",
        OpsMaintenanceDetailView.as_view(),
    ),
    path("internal/operator/workspaces/", OpsWorkspacesView.as_view()),
    path(
        "internal/operator/workspaces/<slug:slug>/actions/", OpsWorkspaceActionView.as_view(),
    ),
    path("internal/operator/billing/", OpsBillingView.as_view()),
    path("internal/operator/billing/refunds/<uuid:refund_id>/", OpsRefundReviewView.as_view()),
    path(
        "internal/operator/delivery/destinations/<uuid:destination_id>/pause/",
        OpsDestinationHoldView.as_view(),
    ),
    path("internal/operator/delivery/", OpsDeliveryView.as_view()),
    path("internal/operator/support/", OpsSupportView.as_view()),
    path("internal/operator/support/<uuid:ticket_id>/", OpsSupportThreadView.as_view()),
    path("internal/operator/support/<uuid:ticket_id>/reply/", OpsSupportReplyView.as_view()),
    path("internal/operator/tickets/", operator_desk.TicketsView.as_view()),
    path("internal/operator/tickets/<uuid:ticket_id>/", operator_desk.TicketView.as_view()),
    path("internal/operator/customers/", operator_desk.CustomersView.as_view()),
    path("internal/operator/customers/<uuid:account_id>/", operator_desk.CustomerView.as_view()),
    path("internal/operator/projects/<uuid:project_id>/", operator_desk.ProjectView.as_view()),
    path("internal/operator/projects/<uuid:project_id>/events/<uuid:event_id>/",
        operator_desk.EventView.as_view()),
    path("internal/operator/audit/", operator_desk.AuditView.as_view()),
    path("internal/operator/support-reports/", SupportReportView.as_view()),
    path("internal/operator/announcements/", AnnouncementsView.as_view()),
    path("internal/operator/commercial-settings/", CommercialPolicyView.as_view()),
    path("", home, name="home"),
    path("how-it-works/", how_it_works, name="how-it-works"),
    path("privacy/", privacy, name="privacy"),
    path("terms/", terms, name="terms"),
    path("support/", support, name="support"),
    path("contact/", contact, name="contact"),
    path("app/", dashboard.console, name="console"),
    path("app/register/", auth_views.sign_up, name="console-register"),
    path("app/login/", auth_views.sign_in, name="console-login"),
    path("app/verify/", auth_views.verify_email, name="console-verify"),
    path("app/tokens/new/", auth_views.control_token, name="console-control-token"),
    path("app/google/start/", auth_views.google_begin, name="console-google-start"),
    path(
        "app/google/callback/",
        auth_views.google_callback,
        name="console-google-callback",
    ),
    path("app/mfa/", mfa_views.mfa_challenge, name="console-mfa-challenge"),
    path("app/mfa/setup/", mfa_views.mfa_setup, name="console-mfa-setup"),
    path("app/security/pending/", mfa_views.mfa_deferred, name="console-mfa-deferred"),
    path(
        "app/mfa/setup/start/", mfa_views.mfa_enrollment_start, name="console-mfa-start"
    ),
    path(
        "app/mfa/setup/confirm/",
        mfa_views.mfa_enrollment_confirm,
        name="console-mfa-confirm",
    ),
    path("app/logout/", auth_views.sign_out, name="console-logout"),
    path(
        "app/invitations/accept/",
        workspace_views.accept_team_invite,
        name="console-invite-accept",
    ),
    path(
        "app/workspaces/<uuid:account_id>/team/",
        workspace_views.team,
        name="console-team",
    ),
    path(
        "app/workspaces/<uuid:account_id>/team/<uuid:member_id>/",
        workspace_views.update_member,
        name="console-team-member",
    ),
    path(
        "app/workspaces/<uuid:account_id>/invitations/<uuid:invite_id>/revoke/",
        workspace_views.revoke_invite,
        name="console-invite-revoke",
    ),
    path(
        "app/projects/create/", dashboard.create_project, name="console-create-project"
    ),
    path(
        "app/projects/<uuid:project_id>/delete/",
        dashboard.delete_project,
        name="console-delete-project",
    ),
    path("app/keys/create/", dashboard.create_key, name="console-create-key"),
    path("app/keys/revoke/", dashboard.revoke_key, name="console-revoke-key"),
    path("app/keys/rotate/", dashboard.rotate_key, name="console-rotate-key"),
    path("app/keys/delete/", dashboard.delete_key, name="console-delete-key"),
    path(
        "app/endpoints/create/",
        dashboard.create_endpoint,
        name="console-create-endpoint",
    ),
    path(
        "app/endpoints/update/",
        dashboard.update_endpoint,
        name="console-update-endpoint",
    ),
    path(
        "app/endpoints/status/",
        dashboard.set_endpoint_status,
        name="console-endpoint-status",
    ),
    path(
        "app/endpoints/delete/",
        dashboard.delete_endpoint,
        name="console-delete-endpoint",
    ),
    path(
        "app/destinations/delivery/",
        dashboard.configure_destination_delivery,
        name="console-destination-delivery",
    ),
    path("app/events/test/", dashboard.send_test_event, name="console-send-test"),
    path(
        "app/sources/create/",
        dashboard.create_incoming_source,
        name="console-source-create",
    ),
    path(
        "app/sources/secret/",
        dashboard.configure_incoming_source_secret,
        name="console-source-secret",
    ),
    path(
        "app/routes/create/",
        dashboard.create_incoming_route,
        name="console-route-create",
    ),
    path(
        "app/bindings/create/",
        dashboard.create_incoming_binding,
        name="console-binding-create",
    ),
    path(
        "app/registration-keys/create/",
        dashboard.create_registration_key,
        name="console-reg-key-create",
    ),
    path(
        "app/registration-keys/revoke/",
        dashboard.revoke_registration_key,
        name="console-reg-key-revoke",
    ),
    path("app/events/<uuid:event_id>/", dashboard.event_details, name="console-event"),
    path(
        "app/projects/<uuid:project_id>/billing/",
        billing.billing_page,
        name="console-billing",
    ),
    path(
        "app/projects/<uuid:project_id>/billing/checkout/",
        billing.paystack_checkout,
        name="console-billing-checkout",
    ),
    path(
        "app/projects/<uuid:project_id>/billing/verify/",
        billing.paystack_verify_payment,
        name="console-billing-verify",
    ),
    path(
        "billing/webhooks/paystack/",
        billing.paystack_webhook,
        name="billing-paystack-webhook",
    ),
    path("health/", health, name="health"),
    path("ready/", readiness, name="readiness"),
    path("status/", operational_status, name="operational-status"),
    path("docs/", documentation, name="docs"),
    path(
        "api/v1/billing/catalog/", public_billing_catalog, name="public-billing-catalog"
    ),
    *legacy_webhook_urlpatterns(),
    *control_urlpatterns(),
]

if settings.DEBUG:
    urlpatterns.append(path("admin/", admin.site.urls))
