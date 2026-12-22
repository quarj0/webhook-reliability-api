"""Verify global mTLS infrastructure without treating it as a customer feature flag."""

import os
from dataclasses import dataclass
from uuid import UUID

import psycopg

from apps.billing.go_escrow import GoEscrowConflict, _target_identity
from apps.controlplane.go_mtls_sync import _PROOF, _PUBLISH, _WORKER_PROOF, _role_can_execute

PRODUCTION_MTLS_DATABASE = "hookstride"
STAGING_MTLS_DATABASE = "hookstride_go_staging"
PRODUCTION_MTLS_HOSTNAME = "mtls.hookstride.com"
_TARGET_PROOF = "mtls_service_target_ready(uuid)"
_LISTENER_PRESENCE = "record_mtls_listener_presence(text,text,timestamptz)"


@dataclass(frozen=True)
class VerifiedMTLSFleetProfile:
    target_id: UUID
    database: str
    publisher_login: str
    worker_login: str
    listener_login: str | None = None
    writer_login: str | None = None
    listener_hostname: str = ""

    @property
    def inbound(self):
        return bool(self.listener_login and self.writer_login)

    def matches(self, target, expected, worker_login):
        return (
            self.database == target.info.dbname
            and self.target_id == expected
            and self.worker_login == worker_login
        )


def verify_mtls_fleet_profile(target, *, expected_target_id, worker_login):
    """Return only verified infrastructure on the bound owner connection.

    Missing/mixed schema or failed mTLS grants do not disable ordinary fleet
    work. Deploying the exact production schema/roles is not a tenant switch.
    """
    try:
        pinned = UUID(str(expected_target_id))
        database = target.info.dbname
        if not pinned.int or not worker_login:
            return None
        if database == STAGING_MTLS_DATABASE:
            if os.environ.get("HOOKSTRIDE_GO_STAGING_MTLS") != "1":
                return None
            prefix = "HOOKSTRIDE_GO_STAGING_MTLS_"
        elif database == PRODUCTION_MTLS_DATABASE:
            if UUID(os.environ.get("HOOKSTRIDE_GO_FLEET_TARGET_ID", "")) != pinned:
                return None
            prefix = "HOOKSTRIDE_GO_MTLS_"
        else:
            return None
        publisher = os.environ.get(prefix + "PUBLISHER_LOGIN", "")
        listener = os.environ.get(prefix + "LISTENER_LOGIN", "")
        writer = os.environ.get(prefix + "INGRESS_WRITER_LOGIN", "")
        if not publisher or publisher == worker_login or _target_identity(target) != pinned:
            return None
        with target.transaction(), target.cursor() as cursor:
            cursor.execute("SET TRANSACTION READ ONLY")
            cursor.execute("SET LOCAL statement_timeout = '2s'")
            cursor.execute(
                """SELECT current_database()=%s AND current_user=session_user
                   AND current_user=pg_get_userbyid(c.relowner)
                   AND to_regclass('hookstride_data.mtls_runtime_authority') IS NOT NULL
                   AND to_regclass('hookstride_data.inbound_mtls_keys') IS NOT NULL
                   FROM pg_class c WHERE c.oid=to_regclass('hookstride_data.projects')""",
                (database,),
            )
            if cursor.fetchone() != (True,):
                return None
            if not _role_can_execute(cursor, publisher, _PUBLISH, restricted=True):
                return None
            if not _role_can_execute(cursor, worker_login, (_WORKER_PROOF,), require_login=True):
                return None
            cursor.execute("SELECT pg_has_role(current_user,to_regrole(%s),'SET')", (publisher,))
            if cursor.fetchone() != (True,):
                return None
            distinct = all((listener, writer)) and len({listener, writer, publisher}) == 3
            if database == PRODUCTION_MTLS_DATABASE:
                distinct = distinct and worker_login not in {listener, writer}
            listener_functions = (_PROOF,)
            writer_functions = (_PROOF,)
            if database == PRODUCTION_MTLS_DATABASE:
                listener_functions += (_TARGET_PROOF, _LISTENER_PRESENCE)
                writer_functions += (_TARGET_PROOF,)
            inbound = (
                distinct and _role_can_execute(
                    cursor, listener, listener_functions, restricted=True, require_login=True,
                )
                and _role_can_execute(cursor, writer, writer_functions, require_login=True)
            )
        return VerifiedMTLSFleetProfile(
            pinned, database, publisher, worker_login,
            listener if inbound else None, writer if inbound else None,
            PRODUCTION_MTLS_HOSTNAME if inbound and database == PRODUCTION_MTLS_DATABASE else "",
        )
    except (GoEscrowConflict, ValueError, TypeError, psycopg.Error):
        return None
