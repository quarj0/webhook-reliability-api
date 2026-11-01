"""Console compatibility module."""
import sys as _sys
from apps.console import dashboard as _impl
_sys.modules[__name__] = _impl
