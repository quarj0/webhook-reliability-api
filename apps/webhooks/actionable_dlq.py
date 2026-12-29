"""Read-only retry lineage resolution for legacy Django history."""

from django.db import connection
from django.db.models import Q, UUIDField
from django.db.models.expressions import RawSQL

from .models import Endpoint, Event

# Fixed table names from the existing schema. Bound project identity and exact
# endpoint equality on every recursive edge prevent cross-scope resolution.
# UNION keeps the work finite for overlapping chains and corrupt cycles.
_RESOLVED = """
WITH RECURSIVE resolved(endpoint_id,id) AS (
    SELECT e.endpoint_id,e.replayed_from_id
    FROM webhooks_event e
    JOIN webhooks_endpoint d ON d.id=e.endpoint_id
    WHERE d.project_id=%s AND e.status='delivered' AND e.replayed_from_id IS NOT NULL
    UNION
    SELECT e.endpoint_id,e.replayed_from_id
    FROM resolved r
    JOIN webhooks_event e ON e.endpoint_id=r.endpoint_id AND e.id=r.id
    WHERE e.replayed_from_id IS NOT NULL
)
SELECT r.id FROM resolved r
JOIN webhooks_event e ON e.id=r.id AND e.endpoint_id=r.endpoint_id
"""


def actionable_failure(project):
    project_id = project._meta.pk.get_db_prep_value(project.pk, connection)
    return (
        Q(status=Event.Status.FAILED, endpoint__transport=Endpoint.Transport.HTTP)
        & ~Q(pk__in=RawSQL(_RESOLVED, (project_id,), output_field=UUIDField()))
    )
