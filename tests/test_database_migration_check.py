"""Migration checks fail closed before copying or exposing private information."""

from unittest.mock import MagicMock, patch

import psycopg
import pytest

from scripts.ops import database_migration_check as check

URL = "postgresql://fixture:never-print-this@db.example.test:5432/app?sslmode=verify-full"


@pytest.mark.parametrize(
    "url",
    [
        "",
        "malformed",
        URL.replace("verify-full", "disable"),
        URL.replace(":5432", ":6543"),
        URL.replace("db.example", "db-pooler.example"),
        URL + "&hostaddr=10.0.0.1",
        URL.replace("never-print-this@", "@"),
    ],
)
def test_unsafe_or_ambiguous_operator_connections_are_rejected_without_values(url):
    with (
        patch.dict("os.environ", {"MIGRATION_FIXTURE_URL": url}),
        pytest.raises(check.CheckFailed) as caught,
    ):
        check.connection_parameters("MIGRATION_FIXTURE_URL")
    assert "never-print-this" not in str(caught.value)
    assert "db.example" not in str(caught.value)


def test_connection_options_cannot_remove_server_read_only_guard():
    with patch.dict("os.environ", {"MIGRATION_FIXTURE_URL": URL + "&options=unsafe"}):
        values = check.connection_parameters("MIGRATION_FIXTURE_URL")
    assert "default_transaction_read_only=on" in values["options"]
    assert values["sslmode"] == "verify-full"


@pytest.mark.parametrize("objects", [[("customer_data", "r")], [("counter", "S")], []])
def test_occupied_target_is_rejected_including_non_table_objects(objects):
    connection = MagicMock()
    connection.execute.return_value.fetchone.return_value = (True,)
    with (
        patch.object(check, "public_objects", return_value=objects),
        pytest.raises(check.CheckFailed, match="occupied"),
    ):
        check.ensure_empty_target(connection)


def test_empty_target_acceptance_is_read_only():
    connection = MagicMock()
    connection.execute.return_value.fetchone.return_value = (False,)
    with patch.object(check, "public_objects", return_value=[]):
        check.ensure_empty_target(connection)
    assert all("SELECT" in call.args[0] for call in connection.execute.call_args_list)


def test_driver_errors_and_customer_values_do_not_reach_public_output(capsys):
    with patch.object(
        check,
        "database",
        side_effect=psycopg.OperationalError(
            "connection to db.example.test failed; password never-print-this; private-row-content"
        ),
    ):
        assert check.main(["preflight"]) == 1
    output = capsys.readouterr()
    assert "OperationalError" in output.err
    for value in ("never-print-this", "db.example.test", "private-row-content"):
        assert value not in output.out + output.err


def test_active_delivery_claims_refuse_final_comparison():
    connection = MagicMock()
    connection.execute.return_value.fetchone.return_value = (1,)
    with pytest.raises(check.CheckFailed, match="Delivery claims remain"):
        check.ensure_quiescent(connection)


@pytest.mark.parametrize("version", [170012, 180007])
def test_constraint_comparison_normalizes_postgres_18_not_null_catalog(version):
    connection = MagicMock()
    connection.info.server_version = version
    connection.execute.return_value.fetchone.return_value = (False,)
    check.integrity_definitions(connection)
    queries = [call.args[0] for call in connection.execute.call_args_list]
    assert any("c.contype<>'n'" in query for query in queries)
    assert any("conenforced" in query for query in queries) == (version >= 180000)


def test_unvalidated_or_unenforced_postgres_18_not_null_fails_closed():
    connection = MagicMock()
    connection.info.server_version = 180007
    connection.execute.return_value.fetchone.return_value = (True,)
    with pytest.raises(check.CheckFailed, match="NOT NULL constraint state"):
        check.integrity_definitions(connection)


def test_migration_key_verification_handles_both_signing_protocols():
    from uuid import uuid4

    from apps.webhooks.signing_secrets import encrypt_signing_secret

    project, legacy_id, standard_id = uuid4(), uuid4(), uuid4()
    legacy_key = "fixture-legacy-secret"
    standard_key = "whsec_AAECAwQFBgcICQoLDA0ODxAREhMUFRYXGBkaGxwdHh8="
    legacy_ciphertext = encrypt_signing_secret(legacy_key, legacy_id, project)
    standard_ciphertext = encrypt_signing_secret(standard_key, standard_id, project)
    connection = MagicMock()
    connection.execute.return_value = [
        (legacy_id, project, "", legacy_ciphertext, "hookstride_hmac", ""),
        (standard_id, project, "", "", "standard_webhooks", standard_ciphertext),
    ]
    assert set(check.signing_keys(connection)) == {
        (str(legacy_id), str(project)), (str(standard_id), str(project)),
    }
    connection.execute.return_value = [
        (standard_id, project, "", legacy_ciphertext, "standard_webhooks", standard_ciphertext),
    ]
    with pytest.raises(check.CheckFailed):
        check.signing_keys(connection)
