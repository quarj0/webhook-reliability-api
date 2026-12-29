"""Limits for synthetic Testing metadata only; no deployment or Go authority."""

from datetime import timedelta

RETENTION = timedelta(hours=48)
MAX_RETAINED_PER_PROJECT = 250
MAX_READ_PAGE = 50
