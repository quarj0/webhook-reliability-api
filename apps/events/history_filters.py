"""Shared dashboard latest-attempt filtering (not any historical attempt)."""

import re

from rest_framework.exceptions import ValidationError


def latest_http_status_range(query_params):
    values = query_params.getlist("latest_http_status")
    if not values:
        return None
    if len(values) != 1:
        raise ValidationError({"latest_http_status": "Provide one latest HTTP status filter."})
    raw = values[0]
    if not raw:
        return None
    if re.fullmatch(r"[1-5]xx", raw):
        lower = int(raw[0]) * 100
        return lower, lower + 99
    if re.fullmatch(r"[1-5][0-9]{2}", raw):
        return int(raw), int(raw)
    raise ValidationError({"latest_http_status": "Use 100–599 or 1xx–5xx."})
