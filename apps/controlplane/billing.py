"""Compatibility alias to the modular billing application."""

import sys as _sys

from apps.billing import billing as _implementation

_sys.modules[__name__] = _implementation
