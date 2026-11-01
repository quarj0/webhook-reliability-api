"""Compatibility import for apps.billing.tasks; retained for existing integrations."""

import sys as _sys

from apps.billing.tasks import *  # noqa: F403

_sys.modules[__name__] = _sys.modules["apps.billing.tasks"]
