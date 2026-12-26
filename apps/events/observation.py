"""Snapshot freshness metadata. Missing timestamps and clock skew remain unknown."""

from datetime import datetime, timedelta

from django.utils import timezone
from django.utils.dateparse import parse_datetime


def observation_timestamp(value):
    if isinstance(value, str) and len(value) <= 64:
        value = parse_datetime(value)
    if not isinstance(value, datetime) or timezone.is_naive(value):
        raise ValueError("Invalid observation timestamp")
    return value


def observation_serving(observed=None, *, explicit=None):
    """Report when served rather than resetting an older cached observation."""
    served = timezone.now()
    timestamp = observation_timestamp(observed) if observed is not None else None
    if explicit is not None:
        declared = observation_timestamp(explicit)
        if timestamp is None or declared != timestamp:
            raise ValueError("Observation is inconsistent with its measurement window")
    age = None
    if timestamp is not None and served >= timestamp:
        age = (served - timestamp) // timedelta(milliseconds=1)
    return {
        "observed_at": observed,
        "served_at": served,
        "observation_age_ms": age,
    }
