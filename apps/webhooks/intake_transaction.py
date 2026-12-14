"""Bound legacy intake lock waits without weakening transactional billing."""
from contextlib import contextmanager

from django.db import OperationalError, connection, transaction
from rest_framework.exceptions import APIException


class IntakeTemporarilyBusy(APIException):
    status_code = 503
    default_code = "INTAKE_TEMPORARILY_BUSY"
    wait = 1

    def __init__(self):
        super().__init__({
            "detail": "Event intake is temporarily busy. Retry the same request.",
            "code": self.default_code,
        })


@contextmanager
def bounded_intake_transaction():
    """Roll back the whole acceptance unit before returning a retryable error.

    The timeout is transaction-local, not a session setting that can leak through
    a pooled connection. It bounds each lock acquisition, not total request time.
    """
    nested = connection.in_atomic_block
    try:
        with transaction.atomic():
            previous = None
            if connection.vendor == "postgresql":
                with connection.cursor() as cursor:
                    if nested:
                        cursor.execute("SELECT current_setting('lock_timeout')")
                        previous = cursor.fetchone()[0]
                    # Preserve any stricter operator-supplied lock budget.
                    cursor.execute(
                        "SELECT set_config('lock_timeout', '500ms', true) "
                        "WHERE current_setting('lock_timeout') = '0' "
                        "OR current_setting('lock_timeout')::interval > interval '500 ms'"
                    )
            yield
            if previous is not None:
                with connection.cursor() as cursor:
                    cursor.execute("SELECT set_config('lock_timeout', %s, true)", [previous])
    except OperationalError as exc:
        # psycopg SQLSTATE: lock_not_available / deadlock_detected. The atomic
        # block has already unwound; never acknowledge a rolled-back event.
        cause = exc.__cause__
        if getattr(cause, "sqlstate", None) in {"55P03", "40P01"}:
            raise IntakeTemporarilyBusy() from exc
        raise
