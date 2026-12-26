"""Mock-only regression tests: CI never contacts live production."""
import importlib.util
import json
import urllib.error
from pathlib import Path
from unittest.mock import patch

import pytest

spec = importlib.util.spec_from_file_location(
    "verify_production_v2_release", Path(__file__).parents[1] / "scripts/verify_production_v2_release.py"
)
gate = importlib.util.module_from_spec(spec)
spec.loader.exec_module(gate)


def test_readiness_gate_only_accepts_real_shape_of_canonical_go_v2():
    with patch.object(gate.urllib.request, "build_opener") as opener:
        response = opener.return_value.open.return_value.__enter__.return_value
        def reset():
            response.status = 200
            response.geturl.return_value = gate.URL
            response.headers = {"X-Hookstride-Data-Plane": "go"}
            response.read.return_value = json.dumps(gate.EXPECTED).encode()

        reset()
        gate.verify()
        req = opener.return_value.open.call_args.args[0]
        assert req.full_url == gate.URL and req.get_header("Authorization") is None
        for attribute, value in (
            ("status", 503), ("geturl.return_value", "https://other.invalid/api/v2/health/"),
            ("headers", {}), ("read.return_value", b'{"status":"ok","runtime":"go","api_version":"v1"}'),
            ("read.return_value", b" " * 8193),
        ):
            reset()
            if "." in attribute:
                getattr(response, attribute.split(".")[0]).return_value = value
            else:
                setattr(response, attribute, value)
            with pytest.raises(RuntimeError):
                gate.verify()


def test_sanitized_response_is_accepted_without_proprietary_header_on_fixed_tls_origin():
    with patch.object(gate.urllib.request, "build_opener") as opener:
        response = opener.return_value.open.return_value.__enter__.return_value
        response.status = 200
        response.geturl.return_value = gate.URL
        response.headers = {}
        response.read.return_value = json.dumps(gate.SANITIZED).encode()
        gate.verify()
        for body, marker in ((gate.SANITIZED, "django"), (gate.EXPECTED, None),
                             ({"status": "ok", "api_version": "v1"}, None)):
            response.headers = {} if marker is None else {"X-Hookstride-Data-Plane": marker}
            response.read.return_value = json.dumps(body).encode()
            with pytest.raises(RuntimeError):
                gate.verify()


def test_readiness_gate_fails_closed_on_redirect_and_transport_error():
    with patch.object(gate.urllib.request, "build_opener") as opener:
        for exc in (urllib.error.HTTPError(gate.URL, 302, "", {}, None), urllib.error.URLError("fixture")):
            opener.return_value.open.side_effect = exc
            with pytest.raises(RuntimeError):
                gate.verify()


def test_workflow_has_tagged_gate_and_final_pre_upload_recheck():
    workflow = (Path(__file__).parents[2] / ".github/workflows/publish-hookstride-cli.yml").read_text()
    assert "if: inputs.release_tag != ''" in workflow
    assert workflow.count("python cli/scripts/verify_production_v2_release.py") == 2
    assert workflow.rfind("python cli/scripts/verify_production_v2_release.py") < workflow.index("uv publish --trusted-publishing")
    assert "environment:\n      name: pypi" in workflow
