"""Compatibility alias to the modular workspaces application."""

import sys as _sys

from apps.workspaces import workspace_views as _implementation

_sys.modules[__name__] = _implementation
