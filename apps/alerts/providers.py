"""Provider contracts for opt-in alert destinations; no HTTP calls here."""
import re
from urllib.parse import parse_qsl, urlsplit

PAGERDUTY_EVENTS_URL = "https://events.pagerduty.com/v2/enqueue"
PROVIDERS = ("discord", "teams", "pagerduty")
_DISCORD_PATH = re.compile(r"/api/webhooks/[0-9]{17,20}/[A-Za-z0-9_-]{20,200}")
_TEAMS_HOST = re.compile(
    r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.environment\.api\.powerplatform\.com",
)
_TEAMS_PATH = re.compile(r"/powerautomate/automations/direct/(?:cu/[0-9]+/)?workflows/"
                         r"[a-fA-F0-9]{32}/triggers/manual/paths/invoke")
_SIGNATURE = re.compile(r"[A-Za-z0-9_-]{20,200}")
_ROUTING_KEY = re.compile(r"[A-Za-z0-9]{32}")


def provider_target(kind, data):
    """Normalize write-only credentials; validated URL is still subject to public egress checks."""
    if kind == "pagerduty":
        key = data.get("routing_key")
        if (set(data) != {"routing_key"} or not isinstance(key, str)
                or not _ROUTING_KEY.fullmatch(key)):
            raise ValueError("Use a 32-character PagerDuty Events API v2 integration key.")
        return {"url": PAGERDUTY_EVENTS_URL, "secret": key}

    url = data.get("url")
    if (set(data) != {"url"} or not isinstance(url, str) or len(url) > 2048
            or any(ord(char) < 33 or ord(char) > 126 for char in url)
            or "\\" in url or "#" in url):
        raise ValueError("Enter a valid provider HTTPS webhook URL.")
    try:
        parsed = urlsplit(url)
        if (parsed.scheme != "https" or not parsed.hostname
                or parsed.netloc not in (parsed.hostname, f"{parsed.hostname}:443")):
            raise ValueError
        if kind == "discord":
            if (parsed.hostname != "discord.com" or "?" in url
                    or not _DISCORD_PATH.fullmatch(parsed.path)):
                raise ValueError
        elif kind == "teams":
            if (not _TEAMS_HOST.fullmatch(parsed.hostname)
                    or not _TEAMS_PATH.fullmatch(parsed.path)):
                raise ValueError
            pairs = parse_qsl(
                parsed.query, strict_parsing=True, keep_blank_values=True, max_num_fields=4,
            )
            query = dict(pairs)
            if (len(pairs) != 4 or set(query) != {"api-version", "sp", "sv", "sig"}
                    or query["api-version"] != "1" or query["sv"] != "1.0"
                    or query["sp"] != "/triggers/manual/run"
                    or not _SIGNATURE.fullmatch(query["sig"])):
                raise ValueError
        else:
            raise ValueError
    except ValueError:
        raise ValueError("Enter a valid provider HTTPS webhook URL.") from None
    return {"url": url, "secret": ""}


def provider_payload(provider, outbox, message, *, kind, secret=""):
    """Format the same redacted alert metadata, never the webhook request body."""
    subject, details = message["subject"], message["text"]
    if provider == "discord":
        return {
            "content": (subject + "\n\n" + details)[:2000],
            "allowed_mentions": {"parse": []},
            "flags": 4,  # SUPPRESS_EMBEDS
        }
    if provider == "teams":
        return {
            "type": "message",
            "attachments": [{
                "contentType": "application/vnd.microsoft.card.adaptive",
                "contentUrl": None,
                "content": {
                    "$schema": "http://adaptivecards.io/schemas/adaptive-card.json",
                    "type": "AdaptiveCard",
                    "version": "1.2",
                    "body": [
                        {"type": "TextBlock", "weight": "Bolder", "text": subject, "wrap": True},
                        {"type": "TextBlock", "text": details, "wrap": True},
                    ],
                },
            }],
        }
    if provider != "pagerduty" or not isinstance(secret, str) or not _ROUTING_KEY.fullmatch(secret):
        raise ValueError("Invalid notification provider credentials.")
    key = f"hookstride:notification:{outbox.pk}"
    if kind == "delivery_recovered":
        raise ValueError("PagerDuty recovery does not change incident status.")
    if kind == "circuit_opened":
        key = f"hookstride:circuit:{outbox.project_id}:{outbox.destination_id}"
    result = {"routing_key": secret, "event_action": "trigger", "dedup_key": key}
    return {
        **result,
        "payload": {
            "summary": subject[:1024],
            "source": f"hookstride/project/{outbox.project_id}",
            "severity": "error",
            "timestamp": outbox.created_at.isoformat(),
            "custom_details": {"message": details, "notification_id": str(outbox.pk)},
        },
    }
