"""Compatibility alias to the modular security application."""

import sys as _sys

from apps.security import middleware as _implementation

_sys.modules[__name__] = _implementation
