from django.urls import path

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

urlpatterns = [
    path(
        "control/v2/auth/mfa/recovery/passkey/status/",
        RecoveryAvailabilityView.as_view(),
        name="control-mfa-recovery-passkey-status",
    ),
    path(
        "control/v2/auth/mfa/recovery/passkey/start/",
        RecoveryAssertionStartView.as_view(),
        name="control-mfa-recovery-passkey-start",
    ),
    path(
        "control/v2/auth/mfa/recovery/passkey/verify/",
        RecoveryAssertionCompleteView.as_view(),
        name="control-mfa-recovery-passkey-verify",
    ),
    path(
        "control/v2/auth/mfa/recovery/reenroll/",
        RecoveryReenrollCompleteView.as_view(),
        name="control-mfa-recovery-reenroll",
    ),
    path(
        "control/v2/security/authenticator/backup-passkeys/",
        RecoveryPasskeysView.as_view(),
        name="control-backup-passkeys",
    ),
    path(
        "control/v2/security/authenticator/backup-passkeys/start/",
        RecoveryRegistrationStartView.as_view(),
        name="control-backup-passkey-start",
    ),
    path(
        "control/v2/security/authenticator/backup-passkeys/complete/",
        RecoveryRegistrationCompleteView.as_view(),
        name="control-backup-passkey-complete",
    ),
    path(
        "control/v2/security/authenticator/backup-passkeys/<uuid:passkey_id>/revoke/",
        RecoveryPasskeyRevokeView.as_view(),
        name="control-backup-passkey-revoke",
    ),
]
