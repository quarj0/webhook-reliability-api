"""Trusted control-plane client for separately commissioned polling management.

The dedicated DB login is execute-only. Never reuse the dashboard read token
or privileged intake/config-sync DB credentials for these operations.
"""

import hashlib
import secrets
from contextlib import contextmanager
from uuid import UUID

import psycopg
from django.conf import settings
from psycopg.conninfo import conninfo_to_dict
from rest_framework.exceptions import APIException, NotFound, ValidationError


class PollingControlUnavailable(APIException):
    status_code = 503
    default_detail = "Polling destination management is temporarily unavailable."


class PollingControlConflict(APIException):
    status_code = 409
    default_detail = "Polling consumer or credential capacity was reached."


@contextmanager
def management_connection():
    dsn = getattr(settings, "GO_POLLING_CONTROL_DATABASE_URL", "")
    if not dsn:
        raise PollingControlUnavailable
    try:
        target = UUID(getattr(settings, "GO_POLLING_TARGET_ID", ""))
        if not target.int:
            raise PollingControlUnavailable
        params = conninfo_to_dict(dsn)
        host = params.get("host", "")
        # Avoid implicit local/default service or TLS hostname overrides.
        if (
            not host or "," in host or not params.get("dbname")
            or not params.get("user") or not params.get("password")
            or set(params) - {
                "host", "port", "dbname", "user", "password", "sslmode", "sslrootcert",
            }
            or (params.get("sslmode") != "verify-full" and not (
                host in {"127.0.0.1", "::1"} and params.get("sslmode") == "disable"
            ))
        ):
            raise PollingControlUnavailable
        if params["dbname"] == "hookstride" and (
            params["user"] != "hookstride_go_polling_control"
            or params.get("sslmode") != "verify-full"
        ):
            raise PollingControlUnavailable
        with psycopg.connect(
            dsn, connect_timeout=3, options="-c statement_timeout=3000 -c lock_timeout=2000",
        ) as conn:
            row = conn.execute(
                "SELECT hookstride_data.polling_control_ready(%s)", (target,),
            ).fetchone()
            if row is None or row[0] is not True:
                raise PollingControlUnavailable
            yield conn
    except (ValueError, TypeError, AttributeError):
        raise PollingControlUnavailable from None
    except psycopg.Error as exc:
        # Do not expose DSNs, tokens, database errors or internal addresses.
        # The owner-installed functions enforce project/environment/transport
        # and reject owner, inherited-role or table-readable logins.
        if exc.sqlstate == "P0002":
            raise NotFound("Polling resource unavailable.") from None
        if exc.sqlstate in {"HSP04", "HSP05", "23505"}:
            raise PollingControlConflict from None
        if exc.sqlstate == "22023":
            raise ValidationError("Invalid polling management request.") from None
        raise PollingControlUnavailable from None


def _one(statement, values):
    with management_connection() as connection:
        row = connection.execute(statement, values).fetchone()
        if row is None:
            raise PollingControlUnavailable
        return row[0]


def _credential_material():
    token = "whpc_" + secrets.token_hex(32)
    return token, hashlib.sha256(token.encode("ascii")).digest(), token[:13] + "..." + token[-4:]


class PollingControlStore:
    @staticmethod
    def project_capability(project, workspace, handoff):
        try:
            target = UUID(settings.GO_POLLING_TARGET_ID)
        except (ValueError, AttributeError, TypeError):
            raise PollingControlUnavailable from None
        result = _one(
            "SELECT hookstride_data.polling_project_capability(%s,%s,%s,%s)",
            (target, workspace, project, handoff),
        )
        if type(result) is not int or result not in {0, 1, 3, 10}:
            raise PollingControlUnavailable
        return result

    @staticmethod
    def inventory(project_id, destination_id):
        return _one(
            "SELECT hookstride_data.polling_control_inventory(%s,%s)",
            (project_id, destination_id),
        )

    @staticmethod
    def create_group(project_id, destination_id, name, group_limit):
        return _one(
            "SELECT hookstride_data.polling_control_create_group(%s,%s,%s,%s)",
            (project_id, destination_id, name, group_limit),
        )

    @staticmethod
    def delete_group(project_id, destination_id, consumer_id, confirmation_name):
        return _one(
            "SELECT hookstride_data.polling_control_delete_group(%s,%s,%s,%s)",
            (project_id, destination_id, consumer_id, confirmation_name),
        )

    @staticmethod
    def list_credentials(project_id, destination_id, consumer_id, cursor, page_size):
        return _one(
            "SELECT hookstride_data.polling_control_list_credentials(%s,%s,%s,%s,%s)",
            (project_id, destination_id, consumer_id, cursor, page_size),
        )

    @staticmethod
    def issue(project_id, destination_id, consumer_id, allow_read, allow_ack, expires_days):
        token, digest, prefix = _credential_material()
        # Compute the expiry using DB time exactly once. The response is only
        # materialized after commit; raw credentials never reach PostgreSQL.
        with management_connection() as connection:
            result = connection.execute(
                """
                WITH grant_data AS MATERIALIZED (
                    SELECT clock_timestamp()+make_interval(days=>%s) AS expires_at
                )
                SELECT hookstride_data.polling_control_issue(%s,%s,%s,%s,%s,%s,%s,expires_at),
                       expires_at FROM grant_data
                """,
                (expires_days, project_id, destination_id, consumer_id, digest, prefix,
                 allow_read, allow_ack),
            ).fetchone()
            if result is None:
                raise PollingControlUnavailable
        return {
            "id": str(result[0]), "token": token, "prefix": prefix,
            "allow_read": allow_read, "allow_ack": allow_ack, "expires_at": result[1],
        }

    @staticmethod
    def rotate(project_id, destination_id, consumer_id, credential_id, expires_days):
        token, digest, prefix = _credential_material()
        with management_connection() as connection:
            result = connection.execute(
                """
                WITH grant_data AS MATERIALIZED (
                    SELECT clock_timestamp()+make_interval(days=>%s) AS expires_at
                )
                SELECT hookstride_data.polling_control_rotate(%s,%s,%s,%s,%s,%s,expires_at),
                       expires_at FROM grant_data
                """,
                (expires_days, project_id, destination_id, consumer_id, credential_id,
                 digest, prefix),
            ).fetchone()
            if result is None:
                raise PollingControlUnavailable
        # The DB preserves the predecessor's actual grant; rotating a
        # read-only key must not silently grant acknowledgement.
        return {
            **result[0], "token": token, "prefix": prefix, "expires_at": result[1],
        }

    @staticmethod
    def revoke(project_id, destination_id, consumer_id, credential_id):
        return _one(
            "SELECT hookstride_data.polling_control_revoke(%s,%s,%s,%s)",
            (project_id, destination_id, consumer_id, credential_id),
        )
