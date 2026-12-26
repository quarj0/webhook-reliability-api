"""Generated shell boundary checks only; no Docker daemon or registry."""

import errno
import os
import struct
import subprocess
from pathlib import Path

import pytest
from prepare_isolated_build import DATA_GUARD, generate

ROOT = Path(__file__).resolve().parent
SOURCE = "25f6d0bb22737de1e80a4734d886847d7d3a0076"
SOCKET_ROOT = "/run/user/1000/hookstride-bridge-AbCdEfGH"
DATA_ROOT = "/home/quarjo/.cache/hookstride-bridge-data-AbCdEfGH"
RAW = (ROOT.parent / ".github/workflows/release2-legacy-bridge-publication.yml").read_bytes()


def test_classic_private_rootless_socket_and_separate_audit():
    out = generate(RAW, SOURCE, SOCKET_ROOT, DATA_ROOT)
    subprocess.run(["bash", "-n"], input=out, text=True, check=True)
    assert out.count("verify_daemon()") == 2
    assert 'export DOCKER_HOST="unix://$ISOLATED_ROOT/docker.sock"' in out
    assert 'DOCKER_HOST="$DOCKER_HOST" ISOLATED_ROOT="$ISOLATED_ROOT"' in out
    assert 'jq -e --arg data "$ISOLATED_STORE"' in out
    assert 'ISOLATED_STORE="$ISOLATED_DATA/store"' in out
    assert out.count("verify_data_directory()") == 2
    assert "Local build guard failed at line" in out
    assert out.index("Checking isolated non-root runtime") < out.index(
        "docker build --network=none"
    )
    assert '--security-opt=no-new-privileges --user=10001:10001 --entrypoint=python "$BASE"' in out
    assert "PASS: isolated non-root runtime" in out
    assert "Exact historical image or bridge proof did not match" in out
    assert 'ISOLATED_DATA="$ISOLATED_DATA"' in out
    assert 'ISOLATED_STORE="$ISOLATED_STORE"' in out
    assert "8589934592" in out and "findmnt" in out
    assert "name=rootless" in out and "io.containerd.snapshotter.v1" in out
    assert "verify-isolated-build-only" in out and "historical-audit-remains-separate" in out
    assert 'python3 -B -E -s "$audit"' not in out and "docker push" not in out
    assert SOURCE in out and "Historical audit remains separately required" in out
    assert "historical-receipt-audit-only" not in out
    assert '"auths":{"ghcr.io":{}}' in out


@pytest.mark.parametrize(
    "path",
    [
        "/var/run/docker.sock",
        "/run/user/0/hookstride-bridge-ABCDEFGH",
        "/run/user/1000/hookstride-bridge-../x",
        "tcp://example.com:2375",
    ],
)
def test_no_other_socket(path):
    with pytest.raises(ValueError):
        generate(RAW, SOURCE, path, DATA_ROOT)


def test_modified_workflow_refused():
    with pytest.raises(ValueError):
        generate(RAW + b"\n", SOURCE, SOCKET_ROOT, DATA_ROOT)


@pytest.mark.parametrize(
    "path",
    [
        "/run/user/1000/hookstride-bridge-AbCdEfGH/data",
        "/var/lib/docker",
        "/home/quarjo/.cache/hookstride-bridge-data-../x",
    ],
)
def test_unapproved_data_root(path):
    with pytest.raises(ValueError):
        generate(RAW, SOURCE, SOCKET_ROOT, path)


def test_startup_wrapper_preflight_scope():
    path = ROOT / "start_isolated_rehearsal.sh"
    raw = path.read_text()
    subprocess.run(["bash", "-n", str(path)], check=True)
    assert 'data=$(mktemp -d "$HOME/.cache/hookstride-bridge-data-XXXXXXXX")' in raw
    assert 'runtime=$(mktemp -d "$XDG_RUNTIME_DIR/hookstride-bridge-XXXXXXXX")' in raw
    assert '"containerd-snapshotter":false' in raw and '"storage-driver":"overlay2"' in raw
    assert 'DOCKERD_ROOTLESS_ROOTLESSKIT_STATE_DIR="$runtime/rootlesskit"' in raw
    assert 'env -i PATH="$PATH" HOME="$HOME" USER="$user" LOGNAME="$user"' in raw
    assert 'env -i PATH="$PATH" HOME="$HOME" DOCKER_CONFIG="$runtime/client"' in raw
    assert 'jobs -pr | grep -Fxq -- "$pid"' in raw
    assert raw.index('jobs -pr | grep -Fxq -- "$pid"') < raw.index('kill "$pid"')
    assert "tail -n" not in raw
    assert 'user_bus="/run/user/$uid/bus"' in raw
    assert 'test "$(stat -c %u "$user_bus")" = "$uid"' in raw
    assert 'DBUS_SESSION_BUS_ADDRESS="$user_bus_address"' in raw
    assert "systemctl --user is-active --quiet dbus.service" in raw
    assert 'DBUS_SESSION_BUS_ADDRESS="${DBUS_SESSION_BUS_ADDRESS' not in raw
    assert 'docker --host "unix://$runtime/docker.sock" info' in raw
    assert raw.index('if test "$mode" = verify-rootless-preflight-only') < raw.index(
        "uv run --no-sync --frozen"
    )
    assert '"$source_revision" --isolated-root "$runtime"' in raw
    assert '--isolated-data-root "$data"' in raw
    for forbidden in (
        "docker context use",
        "systemctl --user enable",
        "systemctl start",
        "sudo ",
        "docker push",
        "rm -rf",
    ):
        assert forbidden not in raw


def check_directory(outer, store):
    return subprocess.run(
        ["python3", "-I", "-c", DATA_GUARD, str(outer), str(store)],
        capture_output=True,
        text=True,
        check=False,
    )


@pytest.mark.parametrize("mode", [0o700, 0o710, 0o711, 0o770, 0o755])
def test_daemon_nested_mode_mutation(tmp_path, mode):
    parent = tmp_path / "private"
    parent.mkdir(mode=0o700)
    store = parent / "store"
    store.mkdir(mode=0o700)
    store.chmod(mode)
    assert (check_directory(parent, store).returncode == 0) is (mode in {0o700, 0o710})


def test_parent_must_remain_private(tmp_path):
    parent = tmp_path / "private"
    parent.mkdir(mode=0o710)
    store = parent / "store"
    store.mkdir(mode=0o710)
    assert check_directory(parent, store).returncode != 0


def test_wrong_nested_path_and_symlink(tmp_path):
    parent = tmp_path / "private"
    parent.mkdir(mode=0o700)
    outside = tmp_path / "outside"
    outside.mkdir(mode=0o700)
    assert check_directory(parent, outside).returncode != 0
    (parent / "store").symlink_to(outside, target_is_directory=True)
    assert check_directory(parent, parent / "store").returncode != 0


def test_parent_acl_refused(tmp_path):
    parent = tmp_path / "private"
    parent.mkdir(mode=0o700)
    store = parent / "store"
    store.mkdir(mode=0o700)
    # Real Linux default ACL, even with owner-private mode. No foreign
    # UID is needed, so the fixture also works in user namespaces.
    acl = struct.pack("<I", 2)
    for tag, perm, identity in (
        (1, 7, -1),
        (4, 0, -1),
        (32, 0, -1),
    ):
        acl += struct.pack("<HHI", tag, perm, identity & 0xFFFFFFFF)
    try:
        os.setxattr(parent, "system.posix_acl_default", acl)
    except OSError as exc:
        if exc.errno in {errno.ENOTSUP, errno.EOPNOTSUPP, errno.EPERM}:
            pytest.skip("local filesystem does not support test ACL")
        raise
    assert "system.posix_acl_default" in os.listxattr(parent)
    assert check_directory(parent, store).returncode != 0


def test_acl_guard_deterministic(tmp_path, monkeypatch):
    import sys

    parent = tmp_path / "private"
    parent.mkdir(mode=0o700)
    store = parent / "store"
    store.mkdir(mode=0o700)
    monkeypatch.setattr(sys, "argv", ["guard", str(parent), str(store)])
    monkeypatch.setattr(os, "listxattr", lambda *_a, **_kw: ["system.posix_acl_default"])
    with pytest.raises(SystemExit, match="Unexpected ACL"):
        exec(DATA_GUARD, {})  # noqa: S102 -- exact static generated guard, synthetic local test
