"""Register destination tasks when the existing Celery worker starts."""

from .filtered_probe import probe_destination_url

__all__ = ["probe_destination_url"]
