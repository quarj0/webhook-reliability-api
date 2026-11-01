"""Workspace compatibility module."""
import sys as _sys
from apps.workspaces import workspace_views as _impl
_sys.modules[__name__] = _impl
