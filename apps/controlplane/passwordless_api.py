"""Compatibility import for apps.security.passwordless_api; retained for existing integrations."""

import sys as _sys

from apps.security.passwordless_api import *  # noqa: F403

_sys.modules[__name__] = _sys.modules["apps.security.passwordless_api"]
