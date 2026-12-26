"""Offline-only generation and rejection tests; no external account or daemon."""

import importlib.util
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent
SRC = "78ba77c7623fb81450b712bd817474b2a7e7926b"
CTRL = "1" * 40
INIT = "initialize-release2-legacy-bridge-package-only"


def module(path):
    spec = importlib.util.spec_from_file_location("fixture", ROOT / path)
    obj = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(obj)
    return obj


def test_owner_marker_only_and_private_scope():
    gen = module("prepare_owner_marker.py").generate
    raw = (ROOT / "templates/private-bridge-bootstrap.yml").read_bytes()
    out = gen(raw, SRC, CTRL, INIT, "")
    subprocess.run(["bash", "-n"], input=out, text=True, check=True)
    assert "FROM scratch" in out
    assert '.visibility == "private"' in out
    assert 'repository.full_name == "quarj0/hookstride-private-release-control"' in out
    assert '[[ "$status" = 401 || "$status" = 403 ]]' in out
    assert "env -i" in out and "GITHUB_RUN_ID" not in out
    assert "curl -q --proto '=https'" in out
    assert out.index("env -i") < out.index("gh api user --jq .login")
    for args in (
        (raw + b"\n", SRC, CTRL, INIT, ""),
        (raw, "main", CTRL, INIT, ""),
        (raw, SRC, CTRL, "publish-release2-legacy-bridge-only", ""),
        (raw, SRC, CTRL, "inspect-bridge-package-only", "latest"),
    ):
        with pytest.raises(ValueError):
            gen(*args)


def test_local_build_cannot_publish_or_fabricate_hosted_evidence():
    gen = module("prepare_owner_local_build.py").generate
    raw = (ROOT.parent / ".github/workflows/release2-legacy-bridge-publication.yml").read_bytes()
    out = gen(raw, SRC)
    subprocess.run(["bash", "-n"], input=out, text=True, check=True)
    assert "production_legacy_receipt_audit.py" in out
    assert "8ae4c5f1f382a887689892888721d96af7b8c301dd3cd905badbe0c19b4c5812" in out
    assert "env -i" in out and "docker push" not in out
    assert "clone --no-checkout --filter=blob:none" in out
    assert 'helper="$RECIPE_HELPER/scripts/ci/legacy_bridge"' in out
    assert 'helper="$PWD/scripts/ci/legacy_bridge"' not in out
    assert "GIT_CONFIG_NOSYSTEM=1 GIT_CONFIG_GLOBAL=/dev/null" in out
    assert 'gitclean -C "$workdir/recipe" archive' in out
    assert 'gitclean -C "$workdir/recipe" checkout' in out
    assert "PYTHONNOUSERSITE=1" in out
    assert out.index("set +x") < out.index("production_legacy_receipt_audit.py")
    assert "GITHUB_RUN_ID" not in out and "GITHUB_RUN_ATTEMPT" not in out
    assert '"execution": "owner-local"' in out
    assert "deployment_authorized" in out
    with pytest.raises(ValueError):
        gen(raw + b"\n", SRC)
    with pytest.raises(ValueError):
        gen(raw, "main")
