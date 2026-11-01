"""Billing compatibility module."""
import sys as _sys
from apps.billing import billing as _impl
_sys.modules[__name__] = _impl
