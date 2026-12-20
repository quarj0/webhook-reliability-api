"""Read-only status reports from the configured Better Stack status page."""

import json
from dataclasses import dataclass, field

import httpx
from django.conf import settings

from .status_provider import _API, _id


class ReportsUnavailable(Exception):
    """Disabled, unconfigured, or failed provider read."""


@dataclass(frozen=True)
class ReadTarget:
    page_id: str
    token: str = field(repr=False)


_client = httpx.Client(timeout=3.0, follow_redirects=False, trust_env=False)


def _target():
    page_id = settings.HOOKSTRIDE_OPS_STATUS_PAGE_ID
    token = settings.HOOKSTRIDE_OPS_STATUS_READ_TOKEN
    if (
        not _id(page_id) or not isinstance(token, str) or not 1 <= len(token) <= 512
        or any(not 33 <= ord(character) <= 126 for character in token)
    ):
        raise ReportsUnavailable
    return ReadTarget(page_id=page_id, token=token)


def _fetch(target, report_id=None, page=None):
    path = f"{_API}/{target.page_id}/status-reports"
    if report_id is not None:
        if not _id(report_id):
            raise ReportsUnavailable
        path += f"/{report_id}"
    params = {"page": page, "per_page": 20} if page is not None else None
    try:
        with _client.stream(
            "GET", path, params=params,
            headers={"Authorization": f"Bearer {target.token}", "Accept": "application/json"},
        ) as response:
            if response.status_code != 200:
                raise ReportsUnavailable
            raw = bytearray()
            for part in response.iter_bytes():
                if len(raw) + len(part) > 256 * 1024:
                    raise ReportsUnavailable
                raw.extend(part)
            body = json.loads(raw)
            if not isinstance(body, dict):
                raise ReportsUnavailable
            return body
    except (httpx.HTTPError, ValueError):
        raise ReportsUnavailable from None


def _validate_report(target, report):
    if (
        not isinstance(report, dict) or report.get("type") != "status_report"
        or not _id(report.get("id")) or not isinstance(report.get("attributes"), dict)
        or str(report["attributes"].get("status_page_id")) != target.page_id
    ):
        raise ReportsUnavailable
    return report


def list_reports(page):
    target = _target()
    result = _fetch(target, page=page)
    reports, pagination = result.get("data"), result.get("pagination")
    if not isinstance(reports, list) or len(reports) > 20 or not isinstance(pagination, dict):
        raise ReportsUnavailable
    return (
        target.page_id,
        [_validate_report(target, report) for report in reports],
        page + 1 if pagination.get("next") and page < 1000 else None,
    )


def get_report(report_id):
    target = _target()
    result = _fetch(target, report_id=report_id)
    report = _validate_report(target, result.get("data"))
    if report["id"] != report_id:
        raise ReportsUnavailable
    included = result.get("included", [])
    if not isinstance(included, list):
        raise ReportsUnavailable
    updates = []
    for update in included[-20:]:
        if (
            not isinstance(update, dict) or update.get("type") != "status_update"
            or not _id(update.get("id")) or not isinstance(update.get("attributes"), dict)
            or str(update["attributes"].get("status_report_id")) != report_id
        ):
            raise ReportsUnavailable
        updates.append(update)
    return report, updates, len(included) > 20
