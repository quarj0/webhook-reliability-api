"""Bounded client for the documented Better Stack status-report endpoints."""

import json
import re
from dataclasses import dataclass, field

import httpx
from django.conf import settings
from django.utils.dateparse import parse_datetime

_API = "https://uptime.betterstack.com/api/v2/status-pages"
_ID = re.compile(r"[1-9][0-9]{0,19}", re.ASCII)
_COMPONENTS = frozenset({"Database", "Delivery pipeline", "Polling API", "Dashboard", "Billing"})
_client = httpx.Client(timeout=3.0, follow_redirects=False, trust_env=False)


class PublicationUnavailable(Exception):
    """No provider write is attempted."""


class PublicationUncertain(Exception):
    """The external effect was not conclusively acknowledged."""


def _id(value):
    return isinstance(value, str) and bool(_ID.fullmatch(value))


@dataclass(frozen=True)
class PublicationTarget:
    page_id: str
    resource_id: str
    token: str = field(repr=False)


def publication_target(component):
    if not settings.HOOKSTRIDE_OPS_STATUS_PUBLISH_ENABLED:
        raise PublicationUnavailable
    page_id = settings.HOOKSTRIDE_OPS_STATUS_PAGE_ID
    token = settings.HOOKSTRIDE_OPS_STATUS_TOKEN
    if (
        not _id(page_id) or not isinstance(token, str) or not 1 <= len(token) <= 512
        or any(not 33 <= ord(character) <= 126 for character in token)
    ):
        raise PublicationUnavailable
    try:
        resources = json.loads(settings.HOOKSTRIDE_OPS_STATUS_RESOURCES)
        if (
            not isinstance(resources, dict) or not resources.keys() <= _COMPONENTS
            or not all(_id(resource) for resource in resources.values())
            or len(set(resources.values())) != len(resources)
        ):
            raise ValueError
        resource_id = resources[component]
    except (ValueError, TypeError, KeyError):
        raise PublicationUnavailable from None
    return PublicationTarget(page_id=page_id, resource_id=resource_id, token=token)


def deliver(target, *, report_id, operation, payload):
    path = f"{_API}/{target.page_id}/status-reports"
    if operation != "create":
        if not _id(report_id):
            raise PublicationUncertain
        path += f"/{report_id}"
    method = "POST"
    expected_code = 201
    if operation == "update":
        path += "/status-updates"
    elif operation == "complete":
        method, expected_code = "PATCH", 200
    expected_type = "status_update" if operation == "update" else "status_report"
    try:
        with _client.stream(
            method, path, json=payload,
            headers={"Authorization": f"Bearer {target.token}", "Accept": "application/json"},
        ) as response:
            if response.status_code != expected_code:
                raise PublicationUncertain
            raw = bytearray()
            for part in response.iter_bytes():
                if len(raw) + len(part) > 256 * 1024:
                    raise PublicationUncertain
                raw.extend(part)
            item = json.loads(raw)["data"]
            attrs = item["attributes"]
            if item["type"] != expected_type or not _id(item["id"]):
                raise PublicationUncertain
            if "affected_resources" in payload and attrs.get("affected_resources") != (
                payload["affected_resources"]
            ):
                raise PublicationUncertain
            if "ends_at" in payload and parse_datetime(attrs["ends_at"]) != parse_datetime(
                payload["ends_at"]
            ):
                raise PublicationUncertain
            if expected_type == "status_report":
                if str(attrs["status_page_id"]) != target.page_id:
                    raise PublicationUncertain
                if operation == "complete" and item["id"] != report_id:
                    raise PublicationUncertain
                if operation == "create" and attrs["report_type"] != payload["report_type"]:
                    raise PublicationUncertain
                if operation == "complete" and attrs["report_type"] != "maintenance":
                    raise PublicationUncertain
                return item["id"]
            if str(attrs["status_report_id"]) != report_id:
                raise PublicationUncertain
            return report_id
    except (httpx.HTTPError, ValueError, TypeError, KeyError):
        raise PublicationUncertain from None
