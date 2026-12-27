"""One delivery channel per reservation; never forward customer webhook payloads."""
import base64
import binascii
import hashlib
import hmac
import json
import re
import time
from urllib.parse import urlsplit

import httpx
from django.conf import settings
from django.core.exceptions import ImproperlyConfigured, ValidationError

from apps.billing.plan_policy import FEATURE_PLANS
from apps.billing.workspace_entitlements import (
    verified_versioned_resource_plan,
    workspace_entitlement,
)
from apps.ingress.secrets import decrypt_secret, encrypt_secret
from apps.webhooks.security import validate_public_webhook_url

from .models import ProjectAlertChannel, ProjectAlertChannelMode, ProjectNotificationChannel
from .providers import PAGERDUTY_EVENTS_URL, PROVIDERS, provider_payload, provider_target
from .transport import post_notification

KINDS = ("slack", "webhook")
FANOUT = "multi"
PLAN_FEATURES = {"slack": "slack_alerts", "webhook": "custom_webhook_alerts"}


def available_channels(project):
    if not settings.WEBHOOK_EGRESS_PROXY:
        return []
    try:
        key = base64.urlsafe_b64decode(settings.WEBHOOK_INGRESS_ENCRYPTION_KEY.encode("ascii"))
    except (ValueError, binascii.Error, UnicodeError):
        return []
    if len(key) != 32:
        return []
    versioned = verified_versioned_resource_plan(project.account_id)
    if versioned is not None:
        if versioned[0] == "unavailable":
            return []
        return [
            kind for kind in KINDS
            if versioned[0] in FEATURE_PLANS[PLAN_FEATURES[kind]]
        ]
    plan = workspace_entitlement(project).plan
    if plan == "free":
        return []
    return [
        kind for kind in KINDS
        if plan in getattr(
            settings, f"HOOKSTRIDE_{kind.upper()}_ALERT_PLANS", FEATURE_PLANS[PLAN_FEATURES[kind]],
        )
        and (
            not settings.HOOKSTRIDE_COMMERCIAL_ENTITLEMENTS_ENABLED
            or plan in FEATURE_PLANS[PLAN_FEATURES[kind]]
        )
    ]


def validate_target(kind, url, *, resolve_dns):
    if not isinstance(url, str) or len(url) > 2048 or any(ord(c) < 33 or ord(c) > 126 for c in url):
        raise ValueError("Enter a valid HTTPS URL.")
    try:
        parsed = urlsplit(url)
        if (parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password
                or parsed.port not in (None, 443) or parsed.fragment or parsed.query
                or "\\" in url):
            raise ValueError(
                "Enter an HTTPS URL on port 443 without credentials, query or fragment."
            )
        if kind == "slack" and (parsed.netloc != "hooks.slack.com"
                or not re.fullmatch(
                    r"/services/[A-Za-z0-9]+/[A-Za-z0-9]+/[A-Za-z0-9]+", parsed.path,
                )):
            raise ValueError("Enter a Slack incoming webhook URL.")
        validate_public_webhook_url(url, resolve_dns=resolve_dns)
    except (ValueError, ValidationError):
        raise ValueError("Invalid or unavailable HTTPS notification destination.") from None
    return url


def aad(project_id, revision):
    return f"notification-channel:v1:{project_id}:{revision}"


def seal_channel(project_id, revision, url, secret):
    return encrypt_secret(json.dumps({"url": url, "secret": secret}), aad(project_id, revision))


def channel_defaults(project_id, owner_id):
    if ProjectAlertChannelMode.objects.filter(project_id=project_id).exists():
        return {"channel_kind": FANOUT}
    # Read the selected revision once at admission. Never reroute old work to
    # a newly configured URL, even if the previous request timed out.
    config = (
        ProjectNotificationChannel.objects.filter(project_id=project_id)
        .only("kind", "revision", "owner_id").first()
    )
    if config is None:
        return {}
    # If another owner configured the channel, admission fails closed until
    # that owner explicitly enables the relevant alert preference.
    return {"channel_kind": config.kind, "channel_revision": config.revision}


def active_channel(outbox):
    if outbox.channel_kind == FANOUT:
        return False
    if ProjectAlertChannelMode.objects.filter(project_id=outbox.project_id).exists():
        rows = ProjectAlertChannel.objects.filter(
            project_id=outbox.project_id, owner_id=outbox.owner_id,
            kind=outbox.channel_kind, enabled=True,
        )
        if outbox.channel_kind == "email" and outbox.channel_revision is None:
            return rows.exists()
        if outbox.channel_kind in KINDS and outbox.channel_revision:
            config = rows.filter(revision=outbox.channel_revision).select_related("project").first()
            return config if config and config.kind in available_channels(config.project) else False
        return False
    if outbox.channel_kind == "email" and outbox.channel_revision is None:
        return True
    if outbox.channel_kind not in KINDS or not outbox.channel_revision:
        return False
    config = ProjectNotificationChannel.objects.filter(
        project_id=outbox.project_id, owner_id=outbox.owner_id,
        kind=outbox.channel_kind, revision=outbox.channel_revision,
    ).select_related("project").first()
    return config if config and config.kind in available_channels(config.project) else False


def send_external(outbox, message, *, kind):
    """Send only safe notification metadata via the existing filtered proxy."""
    config = active_channel(outbox)
    if not config or config is True:
        raise RuntimeError("notification_channel_unavailable")
    return send_configured_external(outbox, message, kind=kind, config=config)


def send_configured_external(outbox, message, *, kind, config):
    """Send a configuration already authorized and revision-pinned by its worker."""
    try:
        target = json.loads(decrypt_secret(
            config.ciphertext, aad(config.project_id, config.revision),
        ))
        if config.kind in PROVIDERS:
            if config.kind == "pagerduty":
                if target["url"] != PAGERDUTY_EVENTS_URL:
                    raise ValueError("invalid notification destination")
                target = provider_target(config.kind, {"routing_key": target["secret"]})
            else:
                target = provider_target(config.kind, {"url": target["url"]})
            url = validate_public_webhook_url(target["url"], resolve_dns=False)
        else:
            url = validate_target(config.kind, target["url"], resolve_dns=False)
        stamp = str(int(time.time()))
        headers = {"Content-Type": "application/json"}
        if config.kind == "slack":
            # Disable Slack URL/media expansion and avoid raw event data.
            body = json.dumps({"text": message["subject"] + "\n" + message["text"],
                               "unfurl_links": False, "unfurl_media": False}).encode()
        elif config.kind in PROVIDERS:
            body = json.dumps(provider_payload(
                config.kind, outbox, message, kind=kind, secret=target["secret"],
            )).encode()
        else:
            secret = target["secret"]
            if not isinstance(secret, str) or len(secret) < 32:
                raise ValueError("invalid secret")
            body = json.dumps({
                "id": str(outbox.pk), "type": kind, "project_id": str(outbox.project_id),
                "created_at": outbox.created_at.isoformat(),
                "title": message["subject"], "message": message["text"],
            }, separators=(",", ":"), ensure_ascii=False).encode()
            digest = hmac.new(
                secret.encode(), stamp.encode() + b"." + body, hashlib.sha256,
            ).hexdigest()
            headers.update({"X-Hookstride-Notification-ID": str(outbox.pk),
                            "X-Hookstride-Timestamp": stamp,
                            "X-Hookstride-Signature": "sha256=" + digest})
        # Don't consume or log the response. Never follow redirects or use
        # environment proxies. The CONNECT proxy validates actual DNS/IP.
        status = post_notification(
            url, body=body, headers=headers, proxy=settings.WEBHOOK_EGRESS_PROXY,
        )
        if not 200 <= status < 300:
            raise RuntimeError("notification_receiver_rejected")
    except (
        ValueError, KeyError, TypeError, ValidationError, ImproperlyConfigured, httpx.HTTPError,
    ):
        raise RuntimeError("notification_transport_failed") from None
