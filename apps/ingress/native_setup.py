"""Managed source metadata and deployment-wide verified provider capability."""

from urllib.parse import urlsplit

from django.conf import settings

BASE_NATIVE_SETUP_PROVIDERS = {
    "checkout": "Checkout.com", "sumsub": "Sumsub", "standard_webhooks": "Standard Webhooks",
}
PREVIEW_NATIVE_SETUP_PROVIDERS = {"gitbucket": "GitBucket", "medusa_cloud": "Medusa Cloud"}
NATIVE_SETUP_PROVIDERS = {**BASE_NATIVE_SETUP_PROVIDERS, **PREVIEW_NATIVE_SETUP_PROVIDERS}
# Existing provider values are already present in the model/legacy choices.
# Keep them separate to avoid duplicate choices or altering historical rows.
CORE_GO_SETUP_PROVIDERS = {"stripe": "Stripe", "github": "GitHub", "paystack": "Paystack"}
GO_NATIVE_SETUP_PROVIDERS = {**NATIVE_SETUP_PROVIDERS, **CORE_GO_SETUP_PROVIDERS}
NATIVE_SETUP_HEADER = "X-Hookstride-Native-Setup"


def setup_providers_for_origin(origin):
    """Provider capability is deployment-wide; callers enforce exact project authority."""
    enabled = {**BASE_NATIVE_SETUP_PROVIDERS, **CORE_GO_SETUP_PROVIDERS}
    if settings.GO_NATIVE_SOURCE_PREVIEW_PROVIDER != "gitbucket":
        return enabled
    try:
        configured = urlsplit(settings.GO_INBOUND_ORIGIN)
        advertised = urlsplit(origin)
        safe_dev_origins = all(
            value.scheme == "https" and value.hostname == "api-dev.hookstride.com"
            and value.port in (None, 443) and not value.username and not value.password
            and not value.query and not value.fragment
            and value.path.rstrip("/") in ("", "/go")
            for value in (configured, advertised)
        )
        if safe_dev_origins:
            enabled["gitbucket"] = PREVIEW_NATIVE_SETUP_PROVIDERS["gitbucket"]
    except (ValueError, TypeError, AttributeError):
        pass
    return enabled
