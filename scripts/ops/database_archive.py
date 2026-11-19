"""Operator-only encrypted PostgreSQL archives; no live connection-string changes.

Requires PostgreSQL client, age and rclone in the dedicated operations image.
Credentials come from private environment files; recovery identity is a private
read-only mount. Backup creation needs only the PUBLIC age recipient. Restoring
decrypts into private tmpfs and refuses an occupied target. No automatic failover.
"""

import argparse
import hashlib
import json
import logging
import os
import re
import subprocess
import sys
import tempfile
import uuid
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from scripts.ops import database_migration_check as checks  # noqa: E402

PG_VARIABLES = {
    "host": "PGHOST",
    "port": "PGPORT",
    "dbname": "PGDATABASE",
    "user": "PGUSER",
    "password": "PGPASSWORD",
    "sslmode": "PGSSLMODE",
    "sslrootcert": "PGSSLROOTCERT",
    "sslcert": "PGSSLCERT",
    "sslkey": "PGSSLKEY",
    "sslcrl": "PGSSLCRL",
    "channel_binding": "PGCHANNELBINDING",
    "connect_timeout": "PGCONNECT_TIMEOUT",
    "options": "PGOPTIONS",
    "application_name": "PGAPPNAME",
}


def base_environment():
    return {"PATH": os.environ["PATH"], "LANG": "C.UTF-8", "HOME": "/nonexistent"}


def client_environment(variable, *, restore=False):
    parameters = checks.connection_parameters(variable)
    if parameters.keys() - PG_VARIABLES.keys():
        raise checks.CheckFailed("Unsupported PostgreSQL client option; inspect privately.")
    values = base_environment()
    values.update({PG_VARIABLES[key]: str(value) for key, value in parameters.items()})
    values["PGAPPNAME"] = "hookstride-private-database-ops"
    values["PGOPTIONS"] = (
        "-c statement_timeout=0" if restore else "-c default_transaction_read_only=on"
    )
    return values


def run(command, *, environment=None, stdout=subprocess.PIPE):
    result = subprocess.run(
        command,
        env=environment or base_environment(),
        stdout=stdout,
        stderr=subprocess.DEVNULL,
        timeout=900,
        check=False,
    )
    if result.returncode:
        raise checks.CheckFailed("Database/archive operation failed; no raw diagnostics emitted.")
    return result.stdout


def fingerprint(path):
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def require_encrypted(path):
    header = b"age-encryption.org/v1\n"
    with path.open("rb") as source:
        if source.read(len(header)) != header:
            raise checks.CheckFailed("Only binary age-encrypted archives may be transferred.")


def create(path):
    if path.exists() or path.is_symlink():
        raise FileExistsError("Archive path already exists.")
    recipient = os.environ.get("HOOKSTRIDE_BACKUP_AGE_RECIPIENT", "")
    if not recipient.startswith("age1"):
        raise checks.CheckFailed("Configure a public age recipient; keep its identity offline.")
    environment = client_environment("HOOKSTRIDE_SOURCE_DATABASE_URL")
    with checks.database("HOOKSTRIDE_SOURCE_DATABASE_URL") as source:
        checks.ensure_source(source)
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    dump = None
    try:
        with os.fdopen(descriptor, "wb") as encrypted:
            dump = subprocess.Popen(
                ["pg_dump", "--format=custom", "--schema=public", "--no-owner", "--no-acl"],
                env=environment,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
            )
            try:
                subprocess.run(
                    ["age", "--encrypt", "--recipient", recipient],
                    stdin=dump.stdout,
                    stdout=encrypted,
                    stderr=subprocess.DEVNULL,
                    env=base_environment(),
                    timeout=900,
                    check=True,
                )
                dump.stdout.close()
                if dump.wait(timeout=10):
                    raise checks.CheckFailed("Database dump failed; incomplete archive removed.")
            finally:
                if dump.poll() is None:
                    dump.kill()
                    dump.wait()
            encrypted.flush()
            os.fsync(encrypted.fileno())
        return {"encrypted": True, "bytes": path.stat().st_size, "sha256": fingerprint(path)}
    except BaseException:
        path.unlink(missing_ok=True)
        raise


def recovery_directory():
    path = Path("/run/recovery")
    mounts = (line.split() for line in Path("/proc/mounts").read_text().splitlines())
    if not any(len(row) > 2 and row[1] == str(path) and row[2] == "tmpfs" for row in mounts):
        raise checks.CheckFailed("Restore requires a private tmpfs mount at /run/recovery.")
    if path.stat().st_mode & 0o077:
        raise checks.CheckFailed("Recovery tmpfs must be private (mode 0700).")
    return path


def restore(path):
    require_encrypted(path)
    identity = os.environ.get("HOOKSTRIDE_BACKUP_AGE_IDENTITY_FILE", "")
    if not identity:
        raise checks.CheckFailed("Mount the separately recovered age identity privately.")
    # Authentication completes before any SQL write. A corrupt/truncated age
    # stream cannot make pg_restore commit a partially authenticated archive.
    with tempfile.TemporaryDirectory(dir=recovery_directory()) as folder:
        archive, listing = Path(folder) / "recovery.dump", Path(folder) / "restore.list"
        with archive.open("xb") as output:
            run(["age", "--decrypt", "--identity", identity, str(path)], stdout=output)
        catalog = run(["pg_restore", "--list", str(archive)]).decode("utf-8")
        listing.write_text(
            "\n".join(
                line
                for line in catalog.splitlines()
                if not re.match(r"\d+;\s+\d+\s+\d+\s+SCHEMA\s+-\s+public\s+", line)
            )
            + "\n"
        )
        with checks.database("HOOKSTRIDE_TARGET_DATABASE_URL") as target:
            checks.ensure_empty_target(target)
        environment = client_environment("HOOKSTRIDE_TARGET_DATABASE_URL", restore=True)
        run(
            [
                "pg_restore",
                "--single-transaction",
                "--exit-on-error",
                "--no-owner",
                "--no-acl",
                "--dbname",
                environment["PGDATABASE"],
                "--use-list",
                str(listing),
                str(archive),
            ],
            environment=environment,
        )
    return {
        "restored": True,
        "target_was_empty": True,
        "single_transaction": True,
        "plaintext_used_private_tmpfs_only": True,
    }


def storage_environment():
    endpoint = os.environ.get("HOOKSTRIDE_BACKUP_S3_ENDPOINT", "")
    url = urlsplit(endpoint)
    bucket = os.environ.get("HOOKSTRIDE_BACKUP_S3_BUCKET", "")
    if (
        url.scheme != "https"
        or not url.hostname
        or url.username
        or url.password
        or url.query
        or url.fragment
        or not re.fullmatch(r"[a-z0-9][a-z0-9.-]{1,62}", bucket)
    ):
        raise checks.CheckFailed("Configure the private HTTPS S3 backup endpoint and bucket.")
    access = os.environ.get("HOOKSTRIDE_BACKUP_S3_ACCESS_KEY_ID", "")
    secret = os.environ.get("HOOKSTRIDE_BACKUP_S3_SECRET_ACCESS_KEY", "")
    region = os.environ.get("HOOKSTRIDE_BACKUP_S3_REGION", "")
    provider = os.environ.get("HOOKSTRIDE_BACKUP_S3_PROVIDER", "Other")
    if provider not in {"Other", "Cloudflare"}:
        raise checks.CheckFailed("Choose the supported S3 provider: Other or Cloudflare.")
    if not all((access, secret, region)):
        raise checks.CheckFailed("Configure private server-only S3 credentials and region.")
    environment = base_environment()
    environment.update(
        {
            "RCLONE_CONFIG": "/dev/null",
            "RCLONE_CONFIG_BACKUP_TYPE": "s3",
            "RCLONE_CONFIG_BACKUP_PROVIDER": provider,
            "RCLONE_CONFIG_BACKUP_ENDPOINT": endpoint,
            "RCLONE_CONFIG_BACKUP_ACCESS_KEY_ID": access,
            "RCLONE_CONFIG_BACKUP_SECRET_ACCESS_KEY": secret,
            "RCLONE_CONFIG_BACKUP_REGION": region,
            "RCLONE_CONFIG_BACKUP_FORCE_PATH_STYLE": "true",
            "RCLONE_CONFIG_BACKUP_LIST_VERSION": "2",
            "RCLONE_CONFIG_BACKUP_NO_CHECK_BUCKET": "true",
            # Supabase does not implement Content-MD5 validation. We verify the
            # downloaded encrypted object ourselves with SHA-256 instead.
            "RCLONE_CONFIG_BACKUP_DISABLE_CHECKSUM": "true",
        }
    )
    return environment, bucket


def upload(path):
    require_encrypted(path)
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,180}\.age", path.name):
        raise checks.CheckFailed("Use a unique UTC/nonce archive filename ending in .age.")
    environment, bucket = storage_environment()
    remote = f"backup:{bucket}/postgres/{path.name}"
    run(["rclone", "copyto", "--immutable", str(path), remote], environment=environment)
    # Verify the actual encrypted bytes from the provider, rather than treating
    # a successful upload or multipart ETag as a SHA-256 content guarantee.
    with tempfile.TemporaryDirectory(dir=path.parent) as folder:
        recovered = Path(folder) / "download.age"
        run(["rclone", "copyto", remote, str(recovered)], environment=environment)
        if fingerprint(path) != fingerprint(recovered):
            raise checks.CheckFailed("Uploaded backup bytes did not verify.")
    return {
        "uploaded": True,
        "download_verified": True,
        "bytes": path.stat().st_size,
        "sha256": fingerprint(path),
    }


def fetch(path):
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,180}\.age", path.name):
        raise checks.CheckFailed("Select an existing encrypted archive filename.")
    environment, bucket = storage_environment()
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    os.close(descriptor)
    try:
        run(
            [
                "rclone",
                "copyto",
                "--ignore-times",
                f"backup:{bucket}/postgres/{path.name}",
                str(path),
            ],
            environment=environment,
        )
        require_encrypted(path)
        return {"downloaded": True, "bytes": path.stat().st_size, "sha256": fingerprint(path)}
    except BaseException:
        path.unlink(missing_ok=True)
        raise


def backup(folder):
    import httpx

    archive = folder / (
        datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ-") + uuid.uuid4().hex + ".dump.age"
    )
    create(archive)
    result = upload(archive)
    completed_at = datetime.now(UTC).isoformat()
    if os.environ.get("HOOKSTRIDE_BACKUP_PUBLISH_STATUS") == "1":
        environment, bucket = storage_environment()
        with tempfile.TemporaryDirectory(dir=folder) as metadata_folder:
            marker = Path(metadata_folder) / "last-verified-backup.json"
            marker.write_text(json.dumps({
                "archive": archive.name,
                "bytes": result["bytes"],
                "completed_at": completed_at,
            }))
            run(["rclone", "copyto", str(marker),
                 f"backup:{bucket}/ops/last-verified-backup.json"], environment=environment)
    heartbeat = os.environ.get("HOOKSTRIDE_BACKUP_HEARTBEAT_URL", "")
    if heartbeat:
        if urlsplit(heartbeat).scheme != "https":
            raise checks.CheckFailed("Backup heartbeat must use HTTPS.")
        # The heartbeat URL contains a capability token. Even an operator who
        # enabled debug logging must not emit it through HTTP client loggers.
        loggers = [logging.getLogger(name) for name in ("httpx", "httpcore")]
        previous = [logger.disabled for logger in loggers]
        try:
            for logger in loggers:
                logger.disabled = True
            response = httpx.get(heartbeat, timeout=15, follow_redirects=False)
        finally:
            for logger, disabled in zip(loggers, previous, strict=True):
                logger.disabled = disabled
        if not 200 <= response.status_code < 300:
            raise checks.CheckFailed("Backup stored, but heartbeat acknowledgement failed.")
    result.update(
        {
            "archive": archive.name,
            "completed_at": completed_at,
            "heartbeat_configured": bool(heartbeat),
        }
    )
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation", choices=["create", "restore", "upload", "fetch", "backup"])
    parser.add_argument("archive", type=Path)
    args = parser.parse_args(argv)
    try:
        result = {
            "create": create,
            "restore": restore,
            "upload": upload,
            "fetch": fetch,
            "backup": backup,
        }[args.operation](args.archive)
        print(json.dumps(result, sort_keys=True))
        return 0
    except checks.CheckFailed as exc:
        print(json.dumps({"passed": False, "reason": str(exc)}), file=sys.stderr)
    except Exception as exc:
        print(json.dumps({"passed": False, "error_type": type(exc).__name__}), file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
