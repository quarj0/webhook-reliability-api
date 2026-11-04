"""Compatibility module retaining historical import paths and test patch targets."""

import sys as _sys

from apps.workspaces.views import *  # noqa: F403

_sys.modules[__name__] = _sys.modules["apps.workspaces.views"]
