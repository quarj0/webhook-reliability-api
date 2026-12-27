from unittest.mock import patch
from uuid import uuid4

from apps.destinations.polling_control_store import management_connection, polling_target


def test_mounted_control_login_is_checked_against_fleet(settings, tmp_path):
    settings.GO_POLLING_TARGET_ID = ""
    settings.GO_POLLING_CONTROL_DATABASE_URL = ""
    target = uuid4()
    dsn = "postgresql://control:fixture@postgres/staging?sslmode=verify-full"
    (tmp_path / "control.url").write_text(dsn + "\n")
    (tmp_path / "target").write_text(str(target))
    with patch("apps.controlplane.polling_secrets.Path", return_value=tmp_path), patch(
        "apps.destinations.polling_control_store.psycopg.connect"
    ) as connect:
        conn = connect.return_value.__enter__.return_value
        conn.execute.return_value.fetchone.return_value = (True,)
        with management_connection() as opened:
            assert opened is conn
            assert polling_target() == target
        assert connect.call_args.args == (dsn,)
        conn.execute.assert_called_once_with(
            "SELECT hookstride_data.polling_control_ready(%s)", (target,)
        )
        # An explicit deployment pin cannot be overridden by a mounted file.
        settings.GO_POLLING_TARGET_ID = str(uuid4())
        assert polling_target() != target
