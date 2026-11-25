from django.conf import settings
from django.core.checks import Error, Tags, register
from django.core.exceptions import ImproperlyConfigured

from .signing_secrets import keyring


@register(Tags.security)
def destination_encryption_settings(app_configs, **kwargs):
    mode = getattr(settings, "WEBHOOK_SIGNING_WRITE_MODE", None)
    if mode is None:  # Offline static-build settings never handle real secrets.
        return []
    if mode not in {"legacy", "encrypted"}:
        return [Error("Invalid WEBHOOK_SIGNING_WRITE_MODE.", id="webhooks.E010")]
    if mode == "legacy":
        if not settings.WEBHOOK_SIGNING_ALLOW_PLAINTEXT:
            return [
                Error(
                    "Legacy writes require the temporary plaintext compatibility setting.",
                    id="webhooks.E011",
                )
            ]
        return []
    if settings.DEBUG and not settings.WEBHOOK_SIGNING_KEYS:
        return []  # Local developers still need a key before creating destinations.
    try:
        keyring()
    except ImproperlyConfigured:
        return [
            Error(
                "Configure WEBHOOK_SIGNING_KEYS before enabling encrypted destination writes.",
                id="webhooks.E012",
            )
        ]
    return []


@register(Tags.security, deploy=True)
def destination_encryption_cutover(app_configs, **kwargs):
    from django.core.checks import Warning

    mode = getattr(settings, "WEBHOOK_SIGNING_WRITE_MODE", None)
    if mode is not None and (mode == "legacy" or settings.WEBHOOK_SIGNING_ALLOW_PLAINTEXT):
        return [
            Warning(
                "Destination signing-key compatibility is enabled. Backfill keys and disable "
                "plaintext reads before closing the encryption gate.",
                id="webhooks.W010",
            )
        ]
    return []
