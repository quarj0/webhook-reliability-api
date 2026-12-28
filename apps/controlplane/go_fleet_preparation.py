"""Discover Django projects and prepare inert Go metadata without granting ownership."""

from apps.webhooks.models import Project

MAX_BATCH_SIZE = 500


def active_project_batches(batch_size):
    """Walk the durable project registry; a tenant UUID is never deployment configuration."""
    if not 1 <= batch_size <= MAX_BATCH_SIZE:
        raise ValueError("Batch size must be between 1 and 500.")

    after = None
    while True:
        projects = Project.objects.filter(
            is_active=True, account__is_active=True, environment=Project.Environment.PRODUCTION,
        )
        if after is not None:
            projects = projects.filter(pk__gt=after)
        ids = list(projects.order_by("pk").values_list("pk", flat=True)[:batch_size])
        if not ids:
            return
        yield ids
        after = ids[-1]


def prepare_inactive_batch(target, project_ids):
    """Insert only missing, disabled metadata; never change existing authority.

    The fixed expired timestamp identifies an unclaimed discovery shell. The
    paid publisher must validate it is unused before adopting a reservation.
    """
    if not project_ids:
        return 0
    with target.transaction(), target.cursor() as cursor:
        cursor.execute("SET LOCAL lock_timeout = '2s'")
        cursor.execute("SET LOCAL statement_timeout = '5s'")
        cursor.execute(
            """INSERT INTO hookstride_data.projects
                   (id, active, monthly_limit, config_expires_at, config_generation)
               SELECT id, false, 0, TIMESTAMPTZ '1970-01-01 00:00:00+00', 0
               FROM unnest(%s::uuid[]) AS candidate(id)
               ORDER BY id
               ON CONFLICT (id) DO NOTHING""",
            (project_ids,),
        )
        return cursor.rowcount
