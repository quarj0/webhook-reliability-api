"""Compatibility alias to the modular accounts application."""

import sys as _sys

from apps.accounts import passwordless as _implementation

_sys.modules[__name__] = _implementation
