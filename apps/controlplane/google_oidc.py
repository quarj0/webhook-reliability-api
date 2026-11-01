"""Compatibility alias to the modular accounts application."""

import sys as _sys

from apps.accounts import google_oidc as _implementation

_sys.modules[__name__] = _implementation
