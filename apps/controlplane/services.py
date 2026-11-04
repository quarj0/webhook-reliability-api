"""Compatibility import for apps.workspaces.services; retained for existing integrations."""

import sys as _sys

from apps.workspaces.services import *  # noqa: F403

_sys.modules[__name__] = _sys.modules["apps.workspaces.services"]
