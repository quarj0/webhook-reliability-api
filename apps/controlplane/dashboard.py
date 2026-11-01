"""Compatibility module: developer console code lives in apps.console.views."""

import sys as _sys

from apps.console.views import *  # noqa: F403

_sys.modules[__name__] = _sys.modules["apps.console.views"]
