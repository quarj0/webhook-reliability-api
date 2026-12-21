"""Managed source metadata and a single-project development pilot."""

from urllib.parse import urlsplit
from uuid import UUID

from django.conf import settings

BASE_NATIVE_SETUP_PROVIDERS = {
    "checkout": "Checkout.com", "sumsub": "Sumsub", "standard_webhooks": "Standard Webhooks",
}
PREVIEW_NATIVE_SETUP_PROVIDERS = {"gitbucket": "GitBucket", "medusa_cloud": "Medusa Cloud"}
NATIVE_SETUP_PROVIDERS = {**BASE_NATIVE_SETUP_PROVIDERS, **PREVIEW_NATIVE_SETUP_PROVIDERS}
NATIVE_SETUP_HEADER = "X-Hookstride-Native-Setup"


def setup_providers_for_project(project_id, origin):
    """The new registrations must not fall back to unscoped or production use."""
    enabled = dict(BASE_NATIVE_SETUP_PROVIDERS)
    if settings.GO_NATIVE_SOURCE_PREVIEW_PROVIDER != "gitbucket":
        return enabled
    try:
        pinned = UUID(settings.GO_NATIVE_SOURCE_PREVIEW_PROJECT)
        configured = urlsplit(settings.GO_INBOUND_ORIGIN)
        advertised = urlsplit(origin)
        safe_dev_origins = all(
            value.scheme == "https" and value.hostname == "api-dev.hookstride.com"
            and value.port in (None, 443) and not value.username and not value.password
            for value in (configured, advertised)
        )
        if pinned.int and pinned == UUID(str(project_id)) and safe_dev_origins:
            enabled["gitbucket"] = PREVIEW_NATIVE_SETUP_PROVIDERS["gitbucket"]
    except (ValueError, TypeError, AttributeError):
        pass
    return enabled
