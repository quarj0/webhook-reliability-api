"""Recurring refresh of existing production Go ownership; never commissions tenants."""

import os
from io import StringIO
from uuid import UUID

from celery import shared_task
from django.core.management import call_command
from django.core.management.base import CommandError


@shared_task(ignore_result=True)
def refresh_production_go_fleet():
    # Staging uses its own publisher and must never enter the production path.
    if os.environ.get("HOOKSTRIDE_GO_FLEET_WORKER_LOGIN") != "hookstride_prod_go_worker":
        return
    try:
        target = UUID(os.environ.get("HOOKSTRIDE_GO_FLEET_TARGET_ID", ""))
        if not target.int:
            raise ValueError
    except ValueError:
        raise CommandError("Production refresh requires a pinned fleet UUID.") from None
    try:
        call_command(
            "commission_go_fleet", production_refresh=True, expected_target_id=target,
            stdout=StringIO(), stderr=StringIO(),
        )
    except Exception:
        # Avoid sending connection details or per-workspace identifiers to the broker log.
        # A failed task remains visible and the next periodic sweep retries.
        raise CommandError("Production fleet configuration refresh failed.") from None
