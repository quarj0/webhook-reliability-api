"""Backup boundaries preserve encryption, private credentials and fail-closed restore."""

import json
from pathlib import Path
from unittest.mock import patch

import pytest

from scripts.ops import database_archive as archive

URL = "postgresql://fixture:private-db-password@db.example.test/app?sslmode=verify-full"


def test_database_client_secrets_are_only_in_child_environment():
    with patch.dict("os.environ", {"FIXTURE_DATABASE_URL": URL, "UNRELATED_SECRET": "never-copy"}):
        values = archive.client_environment("FIXTURE_DATABASE_URL")
    assert values["PGPASSWORD"] == "private-db-password"
    assert values["PGDATABASE"] == "app"
    assert values["PGSSLMODE"] == "verify-full"
    assert "FIXTURE_DATABASE_URL" not in values and "UNRELATED_SECRET" not in values
    assert "default_transaction_read_only=on" in values["PGOPTIONS"]


def test_upload_refuses_unencrypted_database_dump(tmp_path):
    file = tmp_path / "fixture.dump.age"
    file.write_bytes(b"PGDMPprivate-fixture-data")
    with (
        patch.object(archive, "run") as execute,
        pytest.raises(archive.checks.CheckFailed, match="age-encrypted"),
    ):
        archive.upload(file)
    execute.assert_not_called()


def test_encrypted_header_is_accepted_without_reading_entire_file(tmp_path):
    file = tmp_path / "fixture.age"
    file.write_bytes(b"age-encryption.org/v1\nfixture-data")
    archive.require_encrypted(file)


def test_wrong_age_identity_prevents_any_target_sql(tmp_path):
    file = tmp_path / "fixture.age"
    file.write_bytes(b"age-encryption.org/v1\nfixture-data")
    with (
        patch.dict("os.environ", {"HOOKSTRIDE_BACKUP_AGE_IDENTITY_FILE": "/private/key"}),
        patch.object(archive, "recovery_directory", return_value=tmp_path),
        patch.object(archive, "run", side_effect=archive.checks.CheckFailed("Decryption failed")),
        patch.object(archive.checks, "database") as connect,
        pytest.raises(archive.checks.CheckFailed),
    ):
        archive.restore(file)
    connect.assert_not_called()


def test_failed_backup_upload_does_not_signal_healthy_heartbeat(tmp_path):
    with (
        patch.dict("os.environ", {"HOOKSTRIDE_BACKUP_PUBLISH_STATUS": "1"}),
        patch.object(archive, "create"),
        patch.object(archive, "upload", side_effect=archive.checks.CheckFailed("Upload failed")),
        patch.object(archive, "run") as storage,
        patch("httpx.get") as notify,
        pytest.raises(archive.checks.CheckFailed),
    ):
        archive.backup(tmp_path)
    notify.assert_not_called()
    storage.assert_not_called()


def test_backup_marker_is_published_only_after_verified_upload(tmp_path):
    verified = {"bytes": 42, "uploaded": True, "download_verified": True}
    marker = {}

    def inspect_marker(command, *, environment):
        assert command[:2] == ["rclone", "copyto"]
        assert command[-1] == "backup:private-backups/ops/last-verified-backup.json"
        assert environment == {"PATH": "/opt/fake"}
        marker.update(json.loads(Path(command[2]).read_text()))

    with (
        patch.dict("os.environ", {
            "HOOKSTRIDE_BACKUP_PUBLISH_STATUS": "1",
            "HOOKSTRIDE_BACKUP_HEARTBEAT_URL": "",
        }),
        patch.object(archive, "create"),
        patch.object(archive, "upload", return_value=verified) as upload,
        patch.object(
            archive, "storage_environment", return_value=({"PATH": "/opt/fake"}, "private-backups")
        ),
        patch.object(archive, "run", side_effect=inspect_marker) as write,
    ):
        result = archive.backup(tmp_path)
    assert upload.call_count == write.call_count == 1
    assert result["archive"].endswith(".dump.age")
    assert result["download_verified"] is True
    assert marker == {
        "archive": result["archive"],
        "bytes": result["bytes"],
        "completed_at": result["completed_at"],
    }


def test_existing_archives_are_never_overwritten(tmp_path):
    file = tmp_path / "retained.age"
    file.write_bytes(b"retained-private-backup")
    with (
        patch.dict("os.environ", {"HOOKSTRIDE_BACKUP_AGE_RECIPIENT": "age1fixture"}),
        patch.object(archive, "client_environment", return_value={}),
        pytest.raises(FileExistsError),
    ):
        archive.create(file)
    assert file.read_bytes() == b"retained-private-backup"


def test_archive_errors_do_not_print_credentials(tmp_path, capsys):
    with patch.object(
        archive,
        "create",
        side_effect=RuntimeError("private-db-password secret-s3-token customer-data"),
    ):
        assert archive.main(["create", str(tmp_path / "fixture.age")]) == 1
    output = capsys.readouterr()
    assert "RuntimeError" in output.err
    for value in ("private-db-password", "secret-s3-token", "customer-data"):
        assert value not in output.out + output.err


def storage_fixture():
    return {
        "HOOKSTRIDE_BACKUP_S3_ENDPOINT": "https://storage.example.test/storage/v1/s3",
        "HOOKSTRIDE_BACKUP_S3_BUCKET": "private-backups",
        "HOOKSTRIDE_BACKUP_S3_REGION": "fixture-region",
        "HOOKSTRIDE_BACKUP_S3_ACCESS_KEY_ID": "fixture-access",
        "HOOKSTRIDE_BACKUP_S3_SECRET_ACCESS_KEY": "fixture-private-secret",
        "UNRELATED_SIGNING_KEY": "never-copy",
    }


def test_storage_credentials_are_only_in_the_storage_child_environment():
    with patch.dict("os.environ", storage_fixture()):
        environment, bucket = archive.storage_environment()
    assert bucket == "private-backups"
    assert environment["RCLONE_CONFIG_BACKUP_SECRET_ACCESS_KEY"] == "fixture-private-secret"
    assert environment["RCLONE_CONFIG_BACKUP_LIST_VERSION"] == "2"
    assert "UNRELATED_SIGNING_KEY" not in environment
    assert "PGPASSWORD" not in environment


@pytest.mark.parametrize("provider,region", [("Other", "fixture-region"), ("Cloudflare", "auto")])
def test_provider_choice_preserves_bucket_scoped_credentials_and_verification(provider, region):
    with patch.dict(
        "os.environ",
        {
            **storage_fixture(),
            "HOOKSTRIDE_BACKUP_S3_PROVIDER": provider,
            "HOOKSTRIDE_BACKUP_S3_REGION": region,
        },
    ):
        environment, _ = archive.storage_environment()
    assert environment["RCLONE_CONFIG_BACKUP_PROVIDER"] == provider
    assert environment["RCLONE_CONFIG_BACKUP_REGION"] == region
    assert environment["RCLONE_CONFIG_BACKUP_NO_CHECK_BUCKET"] == "true"
    assert environment["RCLONE_CONFIG_BACKUP_SECRET_ACCESS_KEY"] == "fixture-private-secret"


def test_unknown_storage_provider_fails_before_any_upload():
    with (
        patch.dict("os.environ", {**storage_fixture(), "HOOKSTRIDE_BACKUP_S3_PROVIDER": "bad"}),
        pytest.raises(archive.checks.CheckFailed, match="supported S3 provider"),
    ):
        archive.storage_environment()


@pytest.mark.parametrize("corrupt", [False, True])
def test_upload_verifies_downloaded_bytes_and_keeps_credentials_out_of_arguments(tmp_path, corrupt):
    file = tmp_path / "fixture.dump.age"
    data = b"age-encryption.org/v1\nfixture-encrypted-content"
    file.write_bytes(data)

    def execute(command, *, environment):
        assert all("fixture-private-secret" not in value for value in command)
        assert "RCLONE_CONFIG_BACKUP_SECRET_ACCESS_KEY" in environment
        if "--immutable" not in command:
            type(file)(command[-1]).write_bytes(b"corrupt" if corrupt else data)

    with (
        patch.dict("os.environ", storage_fixture()),
        patch.object(archive, "run", side_effect=execute),
    ):
        if corrupt:
            with pytest.raises(archive.checks.CheckFailed, match="did not verify"):
                archive.upload(file)
        else:
            assert archive.upload(file)["download_verified"]
