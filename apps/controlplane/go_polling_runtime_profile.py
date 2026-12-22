"""Verified, optional production fleet publisher for Polling Stream."""

import os
from uuid import UUID

import psycopg
from psycopg.conninfo import conninfo_to_dict

POLLING_PRODUCTION_DATABASE = "hookstride"
POLLING_PUBLISHER = "hookstride_go_fleet_publisher"


def open_production_polling_publisher(connections, target, *, expected_target_id, publisher_login):
    """Return the separate role only when it proves the exact live transport profile.

    The caller already validated the primary owner connection with the same
    expected fleet UUID. Missing or old optional infrastructure must never
    stop ordinary fleet reconciliation.
    """
    dsn = os.environ.get("HOOKSTRIDE_GO_POLLING_PUBLISHER_DATABASE_URL", "")
    if not dsn or target.info.dbname != POLLING_PRODUCTION_DATABASE:
        return None
    try:
        pinned = UUID(os.environ.get("HOOKSTRIDE_GO_FLEET_TARGET_ID", ""))
        if not pinned.int or pinned != expected_target_id or publisher_login != POLLING_PUBLISHER:
            return None
        params = conninfo_to_dict(dsn)
        host = params.get("host", "")
        if (
            not host or "," in host or host != target.info.host
            or int(params.get("port", "5432")) != target.info.port
            or params.get("dbname") != POLLING_PRODUCTION_DATABASE
            or params.get("user") != POLLING_PUBLISHER or target.info.user == POLLING_PUBLISHER
            or not params.get("password") or params.get("sslmode") != "verify-full"
            or set(params) - {
                "host", "port", "dbname", "user", "password", "sslmode", "sslrootcert",
            }
        ):
            return None
        candidate = connections.enter_context(
            psycopg.connect(dsn, autocommit=True, connect_timeout=3),
        )
        with candidate.transaction(), candidate.cursor() as cursor:
            cursor.execute("SET TRANSACTION READ ONLY")
            cursor.execute("SET LOCAL statement_timeout = '2s'")
            cursor.execute("SELECT hookstride_data.polling_publisher_ready(%s)", (pinned,))
            verified = cursor.fetchone() == (True,)
        if (
            verified and candidate.info.user == POLLING_PUBLISHER
            and candidate.info.dbname == POLLING_PRODUCTION_DATABASE
        ):
            return candidate
    except (ValueError, TypeError, AttributeError, psycopg.Error):
        pass
    return None
