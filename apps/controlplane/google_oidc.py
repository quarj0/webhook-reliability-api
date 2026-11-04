"""Compatibility module retaining historical import paths and test patch targets."""

import sys as _sys

from apps.security.google_oidc import *  # noqa: F403

_sys.modules[__name__] = _sys.modules["apps.security.google_oidc"]
