"""Generated shell boundary checks only; no Docker daemon or registry."""

import subprocess
from pathlib import Path

import pytest
from prepare_isolated_build import generate

ROOT = Path(__file__).resolve().parent
SOURCE = "25f6d0bb22737de1e80a4734d886847d7d3a0076"
SOCKET_ROOT = "/run/user/1000/hookstride-bridge-AbCdEfGH"
RAW = (ROOT.parent / ".github/workflows/release2-legacy-bridge-publication.yml").read_bytes()


def test_classic_private_rootless_socket_and_separate_audit():
    out = generate(RAW, SOURCE, SOCKET_ROOT)
    subprocess.run(["bash", "-n"], input=out, text=True, check=True)
    assert out.count("verify_daemon()") == 2
    assert 'export DOCKER_HOST="unix://$ISOLATED_ROOT/docker.sock"' in out
    assert 'DOCKER_HOST="$DOCKER_HOST" ISOLATED_ROOT="$ISOLATED_ROOT"' in out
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
        generate(RAW, SOURCE, path)


def test_modified_workflow_refused():
    with pytest.raises(ValueError):
        generate(RAW + b"\n", SOURCE, SOCKET_ROOT)
