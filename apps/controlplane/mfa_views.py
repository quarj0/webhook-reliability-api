"""Compatibility import for apps.security.mfa_views; retained for existing integrations."""

import sys as _sys

from apps.security.mfa_views import *  # noqa: F403

_sys.modules[__name__] = _sys.modules["apps.security.mfa_views"]
