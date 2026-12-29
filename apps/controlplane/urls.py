from django.urls import path

from apps.alerts.activity import (
    ProjectNotificationActivityView,
    ProjectRecentAlertsView,
)
from apps.alerts.api import ProjectFailureAlertsView, ProjectFailureAlertTestView
from apps.alerts.channel_api import ProjectNotificationChannelView
from apps.alerts.fanout_settings import (
    ProjectAlertChannelKindView,
    ProjectAlertChannelsView,
)
from apps.alerts.issue_api import (
    ProjectAlertIssueMuteDetailView,
    ProjectAlertIssueMutesView,
    ProjectAlertIssueView,
)
from apps.alerts.recovery_api import ProjectRecoveryAlertsView
from apps.api_keys.api_views import (
    ProjectAPIKeyDeleteView,
    ProjectAPIKeyRotateView,
    ProjectAPIKeyScopeCatalogView,
)
from apps.billing.catalog_api import public_billing_catalog
from apps.billing.control_api import (
    BillingCheckoutView,
    BillingOverviewView,
    BillingRenewalView,
    BillingVerifyView,
    FlexBillingCheckoutView,
    WorkspaceDowngradeView,
    WorkspaceTeamRenewalView,
)
from apps.billing.usd_checkout_api import UsdCheckoutView, UsdQuoteView
from apps.destinations.api_views import (
    DestinationDashboardRevealSecretView,
    DestinationDashboardRotateSecretView,
    DestinationDeliveryContractView,
    DestinationDetailView,
    DestinationListView,
    DestinationRotateSecretView,
)
from apps.destinations.go_test import GoDestinationTestView
from apps.destinations.inbound_mtls_api import (
    InboundMTLSCredentialRevokeView,
    InboundMTLSCredentialsView,
    InboundMTLSReadinessView,
)
from apps.destinations.mtls_api import DestinationMTLSPreparationView
from apps.destinations.observability import DestinationObservabilityView
from apps.destinations.payload_preview import DeliveryPayloadPreviewView
from apps.destinations.reachability import DestinationProbeView
from apps.destinations.recovery_health import DestinationRecoveryHealthView
from apps.destinations.recovery_settings import ProjectRecoverySettingsView
from apps.destinations.security_posture import ProjectDeliverySecurityPostureView
from apps.events.api_views import (
    ProjectDeliveryStatsView,
    ProjectDeliveryWindowMetricsView,
    ProjectEventDetailView,
    ProjectEventExportView,
    ProjectEventReplayView,
    ProjectEventsView,
)
from apps.events.bulk_replay import ProjectBulkReplayView
from apps.events.history_revision import ProjectDeliveryHistoryRevisionView
from apps.events.throughput import ProjectDeliveryThroughputView
from apps.ingress.control_api import (
    IncomingBindingsView,
    IncomingConditionRoutesView,
    IncomingRegistrationKeysView,
    IncomingRegistrationRevokeView,
    IncomingRouteConditionsView,
    IncomingRoutesView,
    IncomingSourceDetailView,
    IncomingSourceSecretView,
    IncomingSourcesView,
)
from apps.ingress.forwarding_api import (
    LocalSessionAckView,
    LocalSessionListView,
    LocalSessionPollView,
    LocalSessionRevokeView,
)
from apps.ingress.route_lifecycle import (
    IncomingRouteLifecycleCollectionView,
    IncomingRouteLifecycleDetailView,
)
from apps.ingress.routing_preview import IncomingRoutingPreviewView
from apps.ingress.source_lifecycle import IncomingSourceLifecycleView
from apps.security.account_erasure_api import (
    AccountErasureStartView,
)
from apps.security.account_security_api import (
    AuthenticatorStatusView,
    ManagementTokenIssueView,
    ManagementTokenListView,
    ManagementTokenRevokeView,
    RecoveryCodeRotationView,
)
from apps.security.email_change_api import (
    AccountEmailChangeConfirmView,
    AccountEmailChangeStartView,
)
from apps.security.google_api import GoogleTokenView
from apps.security.login_metadata_api import LoginMetadataView
from apps.security.login_sessions_api import (
    LoginSessionListView,
    LoginSessionRevokeView,
)
from apps.security.mfa_api import (
    MFACompleteView,
    MFAEnrollmentDeferView,
    MFAEnrollmentStartView,
    MFASettingsDisableView,
    MFASettingsStartView,
)
from apps.security.passkey_recovery import (
    RecoveryAssertionCompleteView,
    RecoveryAssertionStartView,
    RecoveryAvailabilityView,
    RecoveryPasskeyRevokeView,
    RecoveryPasskeysView,
    RecoveryReenrollCompleteView,
    RecoveryRegistrationCompleteView,
    RecoveryRegistrationStartView,
)
from apps.security.saml_configuration import WorkspaceSAMLConfigurationView
from apps.security.saml_domains import SAMLDomainDiscoveryView, WorkspaceSAMLDomainView
from apps.security.saml_identity import WorkspaceSAMLBindingView
from apps.security.saml_login import SAMLACSView, SAMLCompleteView, SAMLMetadataView, SAMLStartView
from apps.security.support_api import SupportContactView
from apps.support.announcements import CustomerAnnouncementsView
from apps.support.api import (
    StaffTicketDetailView,
    StaffTicketsView,
    SupportChatView,
    SupportFeedbackView,
    SupportTicketView,
)
from apps.support.assisted_actions import (
    SupportActionConfirmView,
    SupportActionPreviewView,
    SupportProjectActionView,
    SupportWorkspacesView,
)
from apps.support.guest import (
    GuestSupportStartView,
    GuestSupportThreadView,
    GuestSupportVerifyView,
)
from apps.support.human import CustomerHumanView
from apps.workspaces.api_views import (
    WorkspaceAcceptInvitationView,
    WorkspaceMemberView,
    WorkspaceResendInvitationView,
    WorkspaceRevokeInvitationView,
    WorkspaceTeamView,
    WorkspaceTransferOwnerView,
)
from apps.workspaces.provisioning_api import WorkspaceCreateView
from apps.workspaces.settings_api import WorkspaceSettingsView

from .passwordless_api import EmailCodeStartView, EmailCodeVerifyView
from .views import (
    LogoutView,
    MeView,
    ProjectAPIKeyListCreateView,
    ProjectAPIKeyRevokeView,
    ProjectDetailView,
    ProjectListCreateView,
    ProjectSubscriptionView,
    ProjectUsageView,
)

urlpatterns = [
    path(
        "billing/catalog/",
        public_billing_catalog,
        name="control-public-billing-catalog",
    ),
    path(
        "projects/<uuid:project_id>/recovery-settings/",
        ProjectRecoverySettingsView.as_view(),
        name="control-project-recovery-settings",
    ),
    path(
        "workspaces/<uuid:account_id>/",
        WorkspaceSettingsView.as_view(),
        name="control-workspace-settings",
    ),
    path("workspaces/", WorkspaceCreateView.as_view(), name="control-workspace-create"),
    path(
        "workspaces/<uuid:account_id>/saml/members/<uuid:member_id>/",
        WorkspaceSAMLBindingView.as_view(),
        name="control-workspace-saml-binding",
    ),
    path(
        "workspaces/<uuid:account_id>/saml/domain/",
        WorkspaceSAMLDomainView.as_view(),
        name="control-workspace-saml-domain",
    ),
    path(
        "workspaces/<uuid:account_id>/saml/",
        WorkspaceSAMLConfigurationView.as_view(),
        name="control-workspace-saml-configuration",
    ),
    path(
        "account/email-change/",
        AccountEmailChangeStartView.as_view(),
        name="account-email-change-start",
    ),
    path(
        "account/email-change/confirm/",
        AccountEmailChangeConfirmView.as_view(),
        name="account-email-change-confirm",
    ),
    path(
        "account/deletion/",
        AccountErasureStartView.as_view(),
        name="account-erasure-start",
    ),
    path(
        "projects/<uuid:project_id>/local-sessions/",
        LocalSessionListView.as_view(),
        name="control-cli-local-sessions",
    ),
    path(
        "projects/<uuid:project_id>/local-sessions/<uuid:session_id>/poll/",
        LocalSessionPollView.as_view(),
        name="control-cli-local-poll",
    ),
    path(
        "projects/<uuid:project_id>/local-sessions/<uuid:session_id>/revoke/",
        LocalSessionRevokeView.as_view(),
        name="control-cli-local-revoke",
    ),
    path(
        "projects/<uuid:project_id>/local-sessions/<uuid:session_id>/events/<uuid:message_id>/ack/",
        LocalSessionAckView.as_view(),
        name="control-cli-local-ack",
    ),
    path(
        "projects/<uuid:project_id>/recovery-alerts/",
        ProjectRecoveryAlertsView.as_view(),
        name="control-project-recovery-alerts",
    ),
    path(
        "projects/<uuid:project_id>/alerts/",
        ProjectFailureAlertsView.as_view(),
        name="control-project-failure-alerts",
    ),
    path(
        "projects/<uuid:project_id>/alerts/issues/mutes/",
        ProjectAlertIssueMutesView.as_view(),
        name="control-project-alert-issue-mutes",
    ),
    path(
        "projects/<uuid:project_id>/alerts/issues/mutes/<int:mute_id>/",
        ProjectAlertIssueMuteDetailView.as_view(),
        name="control-project-alert-issue-mute-detail",
    ),
    path(
        "projects/<uuid:project_id>/alerts/issues/<uuid:notification_id>/",
        ProjectAlertIssueView.as_view(),
        name="control-project-alert-issue",
    ),
    path(
        "projects/<uuid:project_id>/alerts/channels/",
        ProjectAlertChannelsView.as_view(),
        name="control-project-alert-channels",
    ),
    path(
        "projects/<uuid:project_id>/alerts/channels/<str:kind>/",
        ProjectAlertChannelKindView.as_view(),
        name="control-project-alert-channel-kind",
    ),
    path(
        "projects/<uuid:project_id>/alerts/channel/",
        ProjectNotificationChannelView.as_view(),
        name="control-project-notification-channel",
    ),
    path(
        "projects/<uuid:project_id>/alerts/activity/",
        ProjectNotificationActivityView.as_view(),
        name="control-project-notification-activity",
    ),
    path(
        "projects/<uuid:project_id>/alerts/activity/recent/",
        ProjectRecentAlertsView.as_view(),
        name="control-project-recent-alerts",
    ),
    path(
        "projects/<uuid:project_id>/alerts/test/",
        ProjectFailureAlertTestView.as_view(),
        name="control-project-failure-alert-test",
    ),
    path("auth/register/", EmailCodeStartView.as_view(), name="control-register"),
    path("auth/login/", EmailCodeStartView.as_view(), name="control-login"),
    path("auth/email/start/", EmailCodeStartView.as_view(), name="control-email-start"),
    path("auth/email/verify/", EmailCodeVerifyView.as_view(), name="control-email-verify"),
    path("auth/google/verify/", GoogleTokenView.as_view(), name="control-google-verify"),
    path("auth/logout/", LogoutView.as_view(), name="control-logout"),
    path("auth/saml/discover/", SAMLDomainDiscoveryView.as_view(), name="saml-discover"),
    path("auth/saml/<uuid:account_id>/start/", SAMLStartView.as_view(), name="saml-start"),
    path("auth/saml/<uuid:account_id>/metadata/", SAMLMetadataView.as_view(), name="saml-metadata"),
    path("auth/saml/<uuid:account_id>/acs/", SAMLACSView.as_view(), name="saml-acs"),
    path("auth/saml/complete/", SAMLCompleteView.as_view(), name="saml-complete"),
    path("auth/mfa/enroll/", MFAEnrollmentStartView.as_view(), name="control-mfa-enroll"),
    path("auth/mfa/complete/", MFACompleteView.as_view(), name="control-mfa-complete"),
    path("auth/mfa/defer/", MFAEnrollmentDeferView.as_view(), name="control-mfa-defer"),
    path(
        "auth/mfa/recovery/passkey/status/",
        RecoveryAvailabilityView.as_view(),
        name="control-mfa-recovery-passkey-status",
    ),
    path(
        "auth/mfa/recovery/passkey/start/",
        RecoveryAssertionStartView.as_view(),
        name="control-mfa-recovery-passkey-start",
    ),
    path(
        "auth/mfa/recovery/passkey/verify/",
        RecoveryAssertionCompleteView.as_view(),
        name="control-mfa-recovery-passkey-verify",
    ),
    path(
        "auth/mfa/recovery/reenroll/",
        RecoveryReenrollCompleteView.as_view(),
        name="control-mfa-recovery-reenroll",
    ),
    path("me/", MeView.as_view(), name="control-me"),
    path(
        "security/sessions/",
        LoginSessionListView.as_view(),
        name="control-login-sessions",
    ),
    path(
        "security/sessions/metadata/",
        LoginMetadataView.as_view(),
        name="control-login-metadata",
    ),
    path(
        "security/sessions/<uuid:session_id>/revoke/",
        LoginSessionRevokeView.as_view(),
        name="control-login-session-revoke",
    ),
    path("support/contact/", SupportContactView.as_view(), name="control-support-contact"),
    path("support/ai/", SupportChatView.as_view(), name="support-chat"),
    path(
        "support/workspaces/",
        SupportWorkspacesView.as_view(),
        name="support-workspaces",
    ),
    path(
        "support/project-actions/",
        SupportProjectActionView.as_view(),
        name="support-project-actions",
    ),
    path(
        "support/project-actions/preview/",
        SupportActionPreviewView.as_view(),
        name="support-action-preview",
    ),
    path(
        "support/project-actions/confirm/",
        SupportActionConfirmView.as_view(),
        name="support-action-confirm",
    ),
    path("support/feedback/", SupportFeedbackView.as_view(), name="support-feedback"),
    path("support/tickets/", SupportTicketView.as_view(), name="support-tickets"),
    path("support/human/", CustomerHumanView.as_view(), name="support-human-list"),
    path("support/guest/<uuid:ticket_id>/", GuestSupportThreadView.as_view()),
    path("support/guest/<uuid:ticket_id>/start/", GuestSupportStartView.as_view()),
    path("support/guest/<uuid:ticket_id>/verify/", GuestSupportVerifyView.as_view()),
    path("support/announcements/", CustomerAnnouncementsView.as_view()),
    path(
        "support/human/<uuid:ticket_id>/",
        CustomerHumanView.as_view(),
        name="support-human-detail",
    ),
    path("support/admin/tickets/", StaffTicketsView.as_view(), name="staff-tickets"),
    path(
        "support/admin/tickets/<uuid:ticket_id>/",
        StaffTicketDetailView.as_view(),
        name="staff-ticket-detail",
    ),
    path(
        "security/authenticator/",
        AuthenticatorStatusView.as_view(),
        name="control-authenticator-status",
    ),
    path(
        "security/authenticator/start/",
        MFASettingsStartView.as_view(),
        name="control-mfa-start",
    ),
    path(
        "security/authenticator/disable/",
        MFASettingsDisableView.as_view(),
        name="control-mfa-disable",
    ),
    path(
        "security/management-token/",
        ManagementTokenIssueView.as_view(),
        name="control-management-token",
    ),
    path(
        "security/management-tokens/",
        ManagementTokenListView.as_view(),
        name="control-management-tokens",
    ),
    path(
        "security/management-tokens/<uuid:token_id>/revoke/",
        ManagementTokenRevokeView.as_view(),
        name="control-management-token-revoke",
    ),
    path(
        "security/authenticator/backup-passkeys/",
        RecoveryPasskeysView.as_view(),
        name="control-backup-passkeys",
    ),
    path(
        "security/authenticator/backup-passkeys/start/",
        RecoveryRegistrationStartView.as_view(),
        name="control-backup-passkey-start",
    ),
    path(
        "security/authenticator/backup-passkeys/complete/",
        RecoveryRegistrationCompleteView.as_view(),
        name="control-backup-passkey-complete",
    ),
    path(
        "security/authenticator/backup-passkeys/<uuid:passkey_id>/revoke/",
        RecoveryPasskeyRevokeView.as_view(),
        name="control-backup-passkey-revoke",
    ),
    path(
        "security/authenticator/recovery-codes/rotate/",
        RecoveryCodeRotationView.as_view(),
        name="control-recovery-codes-rotate",
    ),
    path("projects/", ProjectListCreateView.as_view(), name="control-projects"),
    path(
        "projects/<uuid:project_id>/delivery-security/",
        ProjectDeliverySecurityPostureView.as_view(),
        name="control-delivery-security",
    ),
    path(
        "projects/<uuid:project_id>/api-keys/scopes/",
        ProjectAPIKeyScopeCatalogView.as_view(),
        name="control-api-key-scopes",
    ),
    path(
        "projects/<uuid:project_id>/incoming/sources/",
        IncomingSourcesView.as_view(),
        name="control-incoming-sources",
    ),
    path(
        "projects/<uuid:project_id>/incoming/sources/<uuid:source_id>/",
        IncomingSourceDetailView.as_view(),
        name="control-incoming-source-detail",
    ),
    path(
        "projects/<uuid:project_id>/incoming/sources/<uuid:source_id>/lifecycle/",
        IncomingSourceLifecycleView.as_view(),
        name="control-incoming-source-lifecycle",
    ),
    path(
        "projects/<uuid:project_id>/incoming/sources/<uuid:source_id>/secret/",
        IncomingSourceSecretView.as_view(),
        name="control-incoming-source-secret",
    ),
    path(
        "projects/<uuid:project_id>/incoming/sources/<uuid:source_id>/routing-preview/",
        IncomingRoutingPreviewView.as_view(),
        name="control-incoming-routing-preview",
    ),
    path(
        "projects/<uuid:project_id>/incoming/route-lifecycle/",
        IncomingRouteLifecycleCollectionView.as_view(),
        name="control-incoming-route-lifecycle",
    ),
    path(
        "projects/<uuid:project_id>/incoming/route-lifecycle/<uuid:route_id>/",
        IncomingRouteLifecycleDetailView.as_view(),
        name="control-incoming-route-lifecycle-detail",
    ),
    path(
        "projects/<uuid:project_id>/incoming/condition-routes/",
        IncomingConditionRoutesView.as_view(),
        name="control-incoming-condition-routes",
    ),
    path(
        "projects/<uuid:project_id>/incoming/routes/",
        IncomingRoutesView.as_view(),
        name="control-incoming-routes",
    ),
    path(
        "projects/<uuid:project_id>/incoming/routes/<uuid:route_id>/conditions/",
        IncomingRouteConditionsView.as_view(),
        name="control-incoming-route-conditions",
    ),
    path(
        "projects/<uuid:project_id>/incoming/bindings/",
        IncomingBindingsView.as_view(),
        name="control-incoming-bindings",
    ),
    path(
        "projects/<uuid:project_id>/incoming/registration-keys/",
        IncomingRegistrationKeysView.as_view(),
        name="control-incoming-registration-keys",
    ),
    path(
        "projects/<uuid:project_id>/incoming/registration-keys/<uuid:key_id>/revoke/",
        IncomingRegistrationRevokeView.as_view(),
        name="control-incoming-registration-revoke",
    ),
    path(
        "workspaces/invitations/accept/",
        WorkspaceAcceptInvitationView.as_view(),
        name="control-workspace-accept",
    ),
    path(
        "workspaces/<uuid:account_id>/team/",
        WorkspaceTeamView.as_view(),
        name="control-workspace-team",
    ),
    path(
        "workspaces/<uuid:account_id>/members/<uuid:member_id>/",
        WorkspaceMemberView.as_view(),
        name="control-workspace-member",
    ),
    path(
        "workspaces/<uuid:account_id>/owner/transfer/",
        WorkspaceTransferOwnerView.as_view(),
        name="control-workspace-owner-transfer",
    ),
    path(
        "workspaces/<uuid:account_id>/invitations/<uuid:invite_id>/resend/",
        WorkspaceResendInvitationView.as_view(),
        name="control-workspace-invite-resend",
    ),
    path(
        "workspaces/<uuid:account_id>/invitations/<uuid:invite_id>/revoke/",
        WorkspaceRevokeInvitationView.as_view(),
        name="control-workspace-revoke",
    ),
    path(
        "projects/<uuid:project_id>/billing/",
        BillingOverviewView.as_view(),
        name="control-billing-overview",
    ),
    path(
        "projects/<uuid:project_id>/billing/checkout/",
        BillingCheckoutView.as_view(),
        name="control-billing-checkout",
    ),
    path(
        "projects/<uuid:project_id>/billing/flex-checkout/",
        FlexBillingCheckoutView.as_view(),
        name="control-billing-flex-checkout",
    ),
    path(
        "projects/<uuid:project_id>/billing/usd-quote/",
        UsdQuoteView.as_view(),
        name="control-billing-usd-quote",
    ),
    path(
        "projects/<uuid:project_id>/billing/usd-checkout/",
        UsdCheckoutView.as_view(),
        name="control-billing-usd-checkout",
    ),
    path(
        "projects/<uuid:project_id>/billing/renewal/",
        BillingRenewalView.as_view(),
        name="control-billing-renewal",
    ),
    path(
        "projects/<uuid:project_id>/billing/workspace-team-renewal/",
        WorkspaceTeamRenewalView.as_view(),
        name="control-workspace-team-renewal",
    ),
    path(
        "projects/<uuid:project_id>/billing/workspace-downgrade/",
        WorkspaceDowngradeView.as_view(),
        name="control-workspace-downgrade",
    ),
    path(
        "projects/<uuid:project_id>/billing/verify/",
        BillingVerifyView.as_view(),
        name="control-billing-verify",
    ),
    path(
        "projects/<uuid:project_id>/destinations/",
        DestinationListView.as_view(),
        name="control-destination-list",
    ),
    path(
        "projects/<uuid:project_id>/destinations/reachability/",
        DestinationProbeView.as_view(),
        name="control-destination-reachability",
    ),
    path(
        "projects/<uuid:project_id>/destinations/observability/",
        DestinationObservabilityView.as_view(),
        name="control-destination-observability",
    ),
    path(
        "projects/<uuid:project_id>/destinations/<uuid:destination_id>/",
        DestinationDetailView.as_view(),
        name="control-destination-detail",
    ),
    path(
        "projects/<uuid:project_id>/destinations/<uuid:destination_id>/dashboard-reveal-secret/",
        DestinationDashboardRevealSecretView.as_view(),
        name="control-destination-dashboard-reveal",
    ),
    path(
        "projects/<uuid:project_id>/destinations/<uuid:destination_id>/dashboard-rotate-secret/",
        DestinationDashboardRotateSecretView.as_view(),
        name="control-destination-dashboard-rotate",
    ),
    path(
        "projects/<uuid:project_id>/destinations/<uuid:destination_id>/rotate-secret/",
        DestinationRotateSecretView.as_view(),
        name="control-destination-rotate",
    ),
    path(
        "projects/<uuid:project_id>/destinations/<uuid:destination_id>/go-test/",
        GoDestinationTestView.as_view(),
        name="control-destination-go-test",
    ),
    path(
        "projects/<uuid:project_id>/destinations/<uuid:destination_id>/go-test/studio/",
        GoDestinationTestView.as_view(studio=True),
        name="control-destination-go-test-studio",
    ),
    path(
        "projects/<uuid:project_id>/mtls/inbound/",
        InboundMTLSCredentialsView.as_view(),
        name="control-inbound-mtls-credentials",
    ),
    path(
        "projects/<uuid:project_id>/mtls/inbound/readiness/",
        InboundMTLSReadinessView.as_view(),
        name="control-inbound-mtls-readiness",
    ),
    path(
        "projects/<uuid:project_id>/mtls/inbound/credentials/<uuid:credential_id>/",
        InboundMTLSCredentialRevokeView.as_view(),
        name="control-inbound-mtls-credential-revoke",
    ),
    path(
        "projects/<uuid:project_id>/destinations/<uuid:destination_id>/mtls/",
        DestinationMTLSPreparationView.as_view(),
        name="control-destination-mtls-preparation",
    ),
    path(
        "projects/<uuid:project_id>/destinations/<uuid:destination_id>/health/",
        DestinationRecoveryHealthView.as_view(),
        name="control-destination-recovery-health",
    ),
    path(
        "projects/<uuid:project_id>/delivery-preview/",
        DeliveryPayloadPreviewView.as_view(),
        name="control-delivery-payload-preview",
    ),
    path(
        "projects/<uuid:project_id>/destinations/<uuid:destination_id>/delivery/",
        DestinationDeliveryContractView.as_view(),
        name="control-destination-delivery",
    ),
    path(
        "projects/<uuid:project_id>/events/revision/",
        ProjectDeliveryHistoryRevisionView.as_view(),
        name="control-project-delivery-history-revision",
    ),
    path(
        "projects/<uuid:project_id>/events/export/",
        ProjectEventExportView.as_view(),
        name="control-project-event-export",
    ),
    path(
        "projects/<uuid:project_id>/events/",
        ProjectEventsView.as_view(),
        name="control-project-events",
    ),
    path(
        "projects/<uuid:project_id>/events/<uuid:event_id>/",
        ProjectEventDetailView.as_view(),
        name="control-project-event-detail",
    ),
    path(
        "projects/<uuid:project_id>/events/bulk-replay/",
        ProjectBulkReplayView.as_view(),
        name="control-project-bulk-replay",
    ),
    path(
        "projects/<uuid:project_id>/events/<uuid:event_id>/replay/",
        ProjectEventReplayView.as_view(),
        name="control-project-event-replay",
    ),
    path(
        "projects/<uuid:project_id>/delivery-stats/",
        ProjectDeliveryStatsView.as_view(),
        name="control-project-delivery-stats",
    ),
    path(
        "projects/<uuid:project_id>/delivery-throughput/",
        ProjectDeliveryThroughputView.as_view(),
        name="control-project-delivery-throughput",
    ),
    path(
        "projects/<uuid:project_id>/delivery-metrics/",
        ProjectDeliveryWindowMetricsView.as_view(),
        name="control-project-delivery-window-metrics",
    ),
    path(
        "projects/<uuid:project_id>/",
        ProjectDetailView.as_view(),
        name="control-project-detail",
    ),
    path(
        "projects/<uuid:project_id>/usage/",
        ProjectUsageView.as_view(),
        name="control-project-usage",
    ),
    path(
        "projects/<uuid:project_id>/subscription/",
        ProjectSubscriptionView.as_view(),
        name="control-project-subscription",
    ),
    path(
        "projects/<uuid:project_id>/api-keys/<uuid:key_id>/rotate/",
        ProjectAPIKeyRotateView.as_view(),
        name="control-project-api-key-rotate",
    ),
    path(
        "projects/<uuid:project_id>/api-keys/<uuid:key_id>/delete/",
        ProjectAPIKeyDeleteView.as_view(),
        name="control-project-api-key-delete",
    ),
    path(
        "projects/<uuid:project_id>/api-keys/",
        ProjectAPIKeyListCreateView.as_view(),
        name="control-project-api-keys",
    ),
    path(
        "projects/<uuid:project_id>/api-keys/<uuid:key_id>/",
        ProjectAPIKeyRevokeView.as_view(),
        name="control-project-api-key-revoke",
    ),
]
