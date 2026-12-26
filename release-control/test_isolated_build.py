"""Generated shell boundary checks only; no Docker daemon or registry."""

import subprocess
from pathlib import Path

import pytest
from prepare_isolated_build import generate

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
    assert 'jq -e --arg data "$ISOLATED_DATA"' in out
    assert 'ISOLATED_DATA="$ISOLATED_DATA"' in out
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
    assert 'docker --host "unix://$runtime/docker.sock" info' in raw
    assert raw.index('if test "$mode" = verify-rootless-preflight-only') < raw.index(
        "uv run --no-sync --frozen"
    )
    assert '"$source_revision" --isolated-root "$runtime"' in raw
    assert '--isolated-data-root "$data"' in raw
    for forbidden in ("docker context use", "systemctl", "sudo ", "docker push", "rm -rf"):
        assert forbidden not in raw
