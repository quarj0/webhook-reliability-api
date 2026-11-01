"""Compatibility alias to the modular security application."""

import sys as _sys

from apps.security import mfa as _implementation

_sys.modules[__name__] = _implementation
