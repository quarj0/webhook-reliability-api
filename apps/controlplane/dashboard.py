"""Compatibility alias to the modular console application."""

import sys as _sys

from apps.console import dashboard as _implementation

_sys.modules[__name__] = _implementation
