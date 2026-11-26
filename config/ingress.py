from uuid import UUID

from django.core.exceptions import ImproperlyConfigured


def parse_ingress_project_ids(value: str | None) -> frozenset[UUID] | None:
    """Return None for unrestricted admission and an empty set to admit nobody."""
    if value is None or value.strip() == "*":
        return None
    if not value.strip():
        return frozenset()
    try:
        return frozenset(UUID(item.strip()) for item in value.split(","))
    except ValueError as exc:
        raise ImproperlyConfigured(
            "WEBHOOK_INGRESS_PROJECT_IDS must be comma-separated project UUIDs, '*' or blank."
        ) from exc
