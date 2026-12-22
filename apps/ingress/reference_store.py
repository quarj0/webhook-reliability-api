"""Django's dedicated execute-only client for a trusted Go binding receipt."""

from uuid import UUID

import psycopg
from django.conf import settings
from psycopg.conninfo import conninfo_to_dict


def reference_target():
    dsn = settings.GO_TRUSTED_REFERENCE_DATABASE_URL
    try:
        target = UUID(settings.GO_TRUSTED_REFERENCE_TARGET_ID)
        params = conninfo_to_dict(dsn)
        host = params.get("host", "")
        if (
            not target.int or not host or "," in host or not params.get("dbname")
            or not params.get("user") or not params.get("password")
            or set(params) - {
                "host", "port", "dbname", "user", "password", "sslmode", "sslrootcert",
            }
            or (params.get("sslmode") != "verify-full" and not (
                host in {"127.0.0.1", "::1"} and params.get("sslmode") == "disable"
            ))
        ):
            return None
        return dsn, target
    except (TypeError, ValueError, AttributeError, psycopg.Error):
        return None


def reference_publication_ready():
    """Ask the configured execute-only login for a read-only, exact target receipt."""
    config = reference_target()
    if config is None:
        return False
    dsn, target = config
    try:
        with psycopg.connect(dsn, connect_timeout=2, options="-c statement_timeout=1500") as db:
            db.read_only = True
            receipt = db.execute(
                "SELECT hookstride_data.trusted_reference_publisher_ready(%s)", (target,),
            ).fetchone()
        return receipt == (True,)
    except (psycopg.Error, ValueError):
        return False


def _write_reference(operation, *, workspace, project, source, destination, binding, reference):
    config = reference_target()
    if config is None:
        return False
    dsn, target = config
    try:
        with psycopg.connect(
            dsn, connect_timeout=2, options="-c statement_timeout=1500 -c lock_timeout=1000",
        ) as db:
            statement = {
                "publish": "SELECT hookstride_data.publish_trusted_reference_binding"
                           "(%s,%s,%s,%s,%s,%s,%s)",
                "retire": "SELECT hookstride_data.retire_trusted_reference_binding"
                          "(%s,%s,%s,%s,%s,%s,%s)",
            }[operation]
            receipt = db.execute(
                statement, (target, workspace, project, source, destination, binding, reference),
            ).fetchone()
        # The context has committed before returning a success. A failed commit
        # is retried under the same Django binding UUID and cannot assign it again.
        return receipt is not None and receipt[0] is True
    except (psycopg.Error, ValueError):
        return False


def publish_reference_binding(**scope):
    # Emergency rollback immediately stops new publications even before the
    # fleet refreshes already-issued source snapshots. Retirement stays open.
    if not settings.GO_TRUSTED_REFERENCE_ROLLOUT:
        return False
    return _write_reference("publish", **scope)


def retire_reference_binding(**scope):
    return _write_reference("retire", **scope)
