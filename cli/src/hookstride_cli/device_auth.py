"""Browser device login; do not place credentials in CLI settings or output."""
from __future__ import annotations

import contextlib
import json
import os
import re
import secrets
import stat
import time
import uuid
import webbrowser
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx

ORIGINS = {"production": "https://api.hookstride.com", "dev": "https://api-dev.hookstride.com"}
VERIFICATION = {"production": "https://hookstride.com/cli/authorize",
                "dev": "https://hookstride-dev.quarjoba.workers.dev/cli/authorize"}
TOKEN_RE = re.compile(r"whrctl_[0-9a-f]{16}_[A-Za-z0-9_-]{43}\Z")
DEVICE_RE = re.compile(r"[A-Za-z0-9_-]{43}\Z")
USER_RE = re.compile(r"[A-HJ-NP-Z2-9]{4}-[A-HJ-NP-Z2-9]{4}\Z")
MAX_INTERVAL = 30
MAX_FILE = 4096


class DeviceAuthError(Exception):
    """Only safe, credential-free errors reach the caller."""


@dataclass(frozen=True)
class Credential:
    token: str
    expires_at: datetime
    workspace_id: str

    @property
    def usable(self):
        return self.expires_at > datetime.now(UTC)


def _canonical(session):
    return session.api_version == "v2" and ORIGINS.get(session.environment) == session.origin


def credential_dir():
    return Path.home() / ".config" / "hookstride" / "cli-auth"


@contextlib.contextmanager
def _private_dir(*, create=False):
    if os.name != "posix" or not hasattr(os, "O_NOFOLLOW"):
        if create:
            raise DeviceAuthError("Owner-only interactive credential storage is unavailable on this OS. Use a managed environment token.")
        yield None
        return
    path = credential_dir()
    fd = None
    try:
        if create:
            path.mkdir(mode=0o700, parents=True, exist_ok=True)
        try:
            fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        except FileNotFoundError:
            if not create:
                yield None
                return
            raise
        info = os.fstat(fd)
        if info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o700:
            raise DeviceAuthError("CLI credential directory must be owned by you with mode 0700.")
        yield fd
    except OSError:
        raise DeviceAuthError("Cannot access secure local CLI credential storage.") from None
    finally:
        if fd is not None:
            os.close(fd)


@contextlib.contextmanager
def _operation_lock(session, *, create):
    """Serialize local login/logout; never unlink another process's new token."""
    with _private_dir(create=create) as directory:
        if directory is None:
            yield False
            return
        import fcntl
        fd = None
        try:
            fd = os.open(session.environment + ".lock", os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK,
                         0o600, dir_fd=directory)
            info = os.fstat(fd)
            if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
                    or stat.S_IMODE(info.st_mode) != 0o600 or info.st_nlink != 1):
                raise DeviceAuthError("CLI credential lock must be owner-only.")
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise DeviceAuthError("Another CLI login or logout is in progress.") from None
            yield True
        finally:
            if fd is not None:
                os.close(fd)



def _filename(session):
    if not _canonical(session):
        raise DeviceAuthError("Browser login is available only for the selected canonical API v2 environment.")
    return session.environment + ".json"


def _parse_credential(value, *, fresh=False):
    try:
        if not isinstance(value, dict) or set(value) != {"token", "expires_at", "workspace_id"}:
            raise ValueError
        token = value["token"]
        if not isinstance(token, str) or not TOKEN_RE.fullmatch(token):
            raise ValueError
        expires = datetime.fromisoformat(value["expires_at"].replace("Z", "+00:00"))
        if expires.tzinfo is None:
            raise ValueError
        workspace = str(uuid.UUID(value["workspace_id"]))
        if workspace != value["workspace_id"]:
            raise ValueError
        if fresh and not datetime.now(UTC) < expires <= datetime.now(UTC) + timedelta(hours=9):
            raise ValueError
        return Credential(token, expires, workspace)
    except (ValueError, TypeError, AttributeError, KeyError, OverflowError):
        raise DeviceAuthError("Invalid saved or issued CLI credential. No credential was displayed.") from None


def load_credential(session):
    # Never send a saved canonical token to a custom URL or legacy API.
    if not _canonical(session):
        return None
    with _private_dir() as directory:
        if directory is None:
            return None
        try:
            fd = os.open(_filename(session), os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
        except FileNotFoundError:
            return None
        except OSError:
            raise DeviceAuthError("Cannot securely read the saved CLI credential.") from None
        with os.fdopen(fd, "rb") as stream:
            info = os.fstat(stream.fileno())
            if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
                    or stat.S_IMODE(info.st_mode) != 0o600 or info.st_nlink != 1
                    or info.st_size > MAX_FILE):
                raise DeviceAuthError("Saved CLI credential must be a private owner-only regular file.")
            raw = stream.read(MAX_FILE + 1)
        try:
            if len(raw) > MAX_FILE:
                raise ValueError
            return _parse_credential(json.loads(raw))
        except (ValueError, RecursionError, UnicodeError):
            raise DeviceAuthError("Cannot read the saved CLI credential.") from None


def _save_credential(session, credential):
    with _private_dir(create=True) as directory:
        target = _filename(session)
        temporary = ".cli-" + secrets.token_hex(12)
        try:
            fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                         0o600, dir_fd=directory)
            with os.fdopen(fd, "w", encoding="utf-8") as stream:
                os.fchmod(stream.fileno(), 0o600)
                json.dump({"token": credential.token, "expires_at": credential.expires_at.isoformat(),
                           "workspace_id": credential.workspace_id}, stream)
                stream.flush()
                os.fsync(stream.fileno())
            # Atomic no-overwrite: concurrent login must not orphan another
            # valid credential. Never replace an existing session implicitly.
            os.link(temporary, target, src_dir_fd=directory, dst_dir_fd=directory, follow_symlinks=False)
            os.unlink(temporary, dir_fd=directory)
            os.fsync(directory)
        except OSError:
            raise DeviceAuthError("Cannot save CLI credential safely; sign in after clearing the previous session.") from None
        finally:
            with contextlib.suppress(FileNotFoundError):
                os.unlink(temporary, dir_fd=directory)


def _remove_credential(session, expected):
    current = load_credential(session)
    if current != expected:
        raise DeviceAuthError("The saved CLI credential changed. Sign out again to revoke the current session.")
    with _private_dir() as directory:
        if directory is not None:
            os.unlink(_filename(session), dir_fd=directory)
            os.fsync(directory)


def _client(session):
    if not _canonical(session):
        raise DeviceAuthError("Browser login requires the canonical production or dev API v2 origin.")
    # Fixed HTTPS origins, normal verified TLS, no redirects or ambient proxy/CA override.
    return httpx.Client(base_url=ORIGINS[session.environment], timeout=15, follow_redirects=False,
                        trust_env=False, headers={"Accept": "application/json"})


def _json(response):
    try:
        if len(response.content) > 16384:
            raise ValueError
        data = response.json()
        if not isinstance(data, dict):
            raise ValueError
        return data
    except (ValueError, RecursionError):
        raise DeviceAuthError("The authorization API returned an invalid response.") from None


def _revoke(session, credential):
    try:
        with _client(session) as client:
            response = client.post("/control/v2/auth/logout/",
                                   headers={"Authorization": "Bearer " + credential.token})
    except httpx.HTTPError:
        raise DeviceAuthError("Could not verify sign out. Retry logout or revoke the CLI session in your dashboard.") from None
    if response.status_code not in (204, 401):
        raise DeviceAuthError("The CLI session could not be revoked. Use the dashboard login sessions page.")


def _login_locked(session, display, *, no_browser=False):
    previous = load_credential(session)
    if previous:
        if previous.usable:
            raise DeviceAuthError("A CLI session is already saved. Run auth logout before signing in again.")
        _remove_credential(session, previous)

    try:
        with _client(session) as client:
            response = client.post("/control/v2/auth/cli/device/start/", json={})
            if response.status_code != 201:
                raise DeviceAuthError("Browser CLI authorization is unavailable at this API.")
            challenge = _json(response)
            if (set(challenge) != {"device_code", "user_code", "verification_uri", "expires_in", "interval"}
                    or not isinstance(challenge["device_code"], str) or not DEVICE_RE.fullmatch(challenge["device_code"])
                    or not isinstance(challenge["user_code"], str) or not USER_RE.fullmatch(challenge["user_code"])
                    or challenge["verification_uri"] != VERIFICATION[session.environment]
                    or type(challenge["expires_in"]) is not int or not 1 <= challenge["expires_in"] <= 600
                    or type(challenge["interval"]) is not int or not 5 <= challenge["interval"] <= MAX_INTERVAL):
                raise DeviceAuthError("The authorization challenge was invalid. No browser page opened.")
            interval = challenge["interval"]
            deadline = time.monotonic() + challenge["expires_in"]
            display("Open " + VERIFICATION[session.environment])
            display("Enter code: " + challenge["user_code"])
            display("Sign in with MFA, choose your workspace and confirm access.")
            if not no_browser:
                with contextlib.suppress(webbrowser.Error, OSError):
                    webbrowser.open(VERIFICATION[session.environment], new=2)
            while time.monotonic() + interval < deadline:
                time.sleep(interval)
                response = client.post("/control/v2/auth/cli/device/poll/",
                                       json={"device_code": challenge["device_code"]})
                data = _json(response)
                if response.status_code == 200:
                    credential = _parse_credential(data, fresh=True)
                    try:
                        _save_credential(session, credential)
                    except DeviceAuthError:
                        # No token printed or silently overwritten; best effort
                        # revoke exactly the newly issued interactive session.
                        try:
                            _revoke(session, credential)
                        except DeviceAuthError:
                            raise DeviceAuthError("Credential storage failed. Revoke the new CLI session in the dashboard.") from None
                        raise
                    display("Authenticated. Your CLI session is saved locally until expiry.")
                    return credential
                if response.status_code != 400:
                    raise DeviceAuthError("Authorization could not be completed. No automatic retry was sent.")
                error = data.get("error")
                if error == "authorization_pending":
                    continue
                if error == "slow_down":
                    server_interval = data.get("interval")
                    if (type(server_interval) is not int
                            or not min(MAX_INTERVAL, interval + 5) <= server_interval <= MAX_INTERVAL):
                        raise DeviceAuthError("Invalid authorization polling interval.")
                    interval = server_interval
                    continue
                if error == "access_denied":
                    raise DeviceAuthError("Browser authorization was denied.")
                if error in ("expired_token", "invalid_grant"):
                    break
                raise DeviceAuthError("Unknown authorization response. Stop and sign in again.")
    except (httpx.HTTPError, KeyboardInterrupt):
        # A dropped one-time token response is uncertain; never poll it again.
        raise DeviceAuthError("Authorization stopped. Check dashboard login sessions before starting again.") from None
    raise DeviceAuthError("The CLI authorization code expired. Start again with auth login.")


def login(session, display, *, no_browser=False):
    if not _canonical(session):
        raise DeviceAuthError("Use a canonical API v2 environment for browser sign-in.")
    with _operation_lock(session, create=True):
        return _login_locked(session, display, no_browser=no_browser)


def logout(session):
    if not _canonical(session):
        return False
    with _operation_lock(session, create=False) as locked:
        if not locked:
            return False
        credential = load_credential(session)
        if credential is None:
            return False
        if credential.usable:
            _revoke(session, credential)
        _remove_credential(session, credential)
        return True
