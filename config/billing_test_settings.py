"""Isolated revised catalog for mocked backend and loopback browser tests."""

from .billing_catalog import catalog_defaults
from .settings import *  # noqa: F403
from .settings import env_optional_int

_revised_default, HOOKSTRIDE_DIRECT_PLANS = catalog_defaults(revised=True)
CONTROL_DEFAULT_EVENT_QUOTA = env_optional_int("CONTROL_DEFAULT_EVENT_QUOTA", _revised_default)
HOOKSTRIDE_FREE_PLAN = {
    "code": "free",
    "monthly_event_quota": CONTROL_DEFAULT_EVENT_QUOTA,
    "currency": "GHS",
}
