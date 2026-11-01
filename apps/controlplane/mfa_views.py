"""Compatibility alias to the modular security application."""

import sys as _sys

from apps.security import mfa_views as _implementation

_sys.modules[__name__] = _implementation
