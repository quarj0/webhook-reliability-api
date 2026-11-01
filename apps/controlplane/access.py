"""Workspace compatibility module."""
import sys as _sys
from apps.workspaces import access as _impl
_sys.modules[__name__] = _impl
