"""Mock-only regression tests: CI never contacts live production."""
import importlib.util
import io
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
        gate.verify_one(gate.URL)
        req = opener.return_value.open.call_args.args[0]
        assert req.full_url == gate.URL and req.get_header("Authorization") is None
        for attribute, value in (
            ("status", 503), ("geturl.return_value", "https://other.invalid/api/v2/health/"),
            ("headers", {"X-Hookstride-Data-Plane": "django"}), ("read.return_value", b'{"status":"ok","runtime":"go","api_version":"v1"}'),
            ("read.return_value", b" " * 8193),
        ):
            reset()
            if "." in attribute:
                getattr(response, attribute.split(".")[0]).return_value = value
            else:
                setattr(response, attribute, value)
            with pytest.raises(RuntimeError):
                gate.verify_one(gate.URL)


def test_sanitized_response_is_accepted_without_proprietary_header_on_fixed_tls_origin():
    with patch.object(gate.urllib.request, "build_opener") as opener:
        response = opener.return_value.open.return_value.__enter__.return_value
        response.status = 200
        response.geturl.return_value = gate.URL
        response.headers = {}
        response.read.return_value = json.dumps(gate.SANITIZED).encode()
        gate.verify_one(gate.URL)
        for body, marker in ((gate.SANITIZED, "django"), (gate.EXPECTED, "django"),
                             ({"status": "ok", "api_version": "v1"}, None)):
            response.headers = {} if marker is None else {"X-Hookstride-Data-Plane": marker}
            response.read.return_value = json.dumps(body).encode()
            with pytest.raises(RuntimeError):
                gate.verify_one(gate.URL)


def test_tagged_probe_proves_both_canonical_origins_and_phase_one_without_marker():
    with patch.object(gate.urllib.request, "build_opener") as opener:
        response = opener.return_value.open.return_value.__enter__.return_value
        response.status = 200
        response.geturl.side_effect = [gate.URL, gate.DEV_URL]
        response.headers = {}  # Phase 1: header removed, runtime body retained.
        response.read.return_value = json.dumps(gate.EXPECTED).encode()
        with patch.object(gate, "verify_device_route") as device, patch.object(gate, "verify_browser_page") as browser:
            gate.verify()
            assert device.call_count == 8
            assert browser.call_count == 2
        requests = [call.args[0] for call in opener.return_value.open.call_args_list]
        assert [request.full_url for request in requests] == [gate.URL, gate.DEV_URL]
        assert all(request.get_header("Authorization") is None for request in requests)
        response.geturl.side_effect = [gate.URL, "https://other.invalid/api/v2/health/"]
        with pytest.raises(RuntimeError):
            gate.verify()


def test_readiness_gate_fails_closed_on_redirect_and_transport_error():
    with patch.object(gate.urllib.request, "build_opener") as opener:
        for exc in (urllib.error.HTTPError(gate.URL, 302, "", {}, None), urllib.error.URLError("fixture")):
            opener.return_value.open.side_effect = exc
            with pytest.raises(RuntimeError):
                gate.verify_one(gate.URL)


def test_workflow_has_tagged_gate_and_final_pre_upload_recheck():
    workflow = (Path(__file__).parents[2] / ".github/workflows/publish-hookstride-cli.yml").read_text()
    assert "if: inputs.release_tag != ''" in workflow
    assert workflow.count("python cli/scripts/verify_production_v2_release.py") == 2
    assert workflow.rfind("python cli/scripts/verify_production_v2_release.py") < workflow.index("uv publish --trusted-publishing")
    assert "environment:\n      name: pypi" in workflow


def test_device_route_gate_requires_exact_post_only_and_authenticated_guards():
    origin = gate.API_ORIGINS[0]
    for route, expected in gate.DEVICE_PATHS.items():
        url = f"{origin}/control/v2/auth/cli/device/{route}/"
        def error(status=expected, endpoint=url, headers=None, expected=expected):
            if headers is None:
                headers = {
                    "Cache-Control": "private, no-store",
                    "Content-Type": "application/json",
                    "Allow": "POST, OPTIONS",
                    **({"WWW-Authenticate": "Bearer"} if expected == 401 else {}),
                }
            return urllib.error.HTTPError(
                endpoint, status, "", headers, io.BytesIO(b'{"detail":"fixture"}'),
            )
        with patch.object(gate.urllib.request, "build_opener") as opener:
            opener.return_value.open.side_effect = error()
            gate.verify_device_route(origin, route, expected)
            request = opener.return_value.open.call_args.args[0]
            assert request.get_method() == "GET"
            assert request.full_url == url and request.get_header("Authorization") is None
            for invalid in (
                error(404), error(302), error(endpoint="https://other.invalid/"),
                error(headers={"Allow": "GET, POST", "Content-Type": "application/json"}),
            ):
                opener.return_value.open.side_effect = invalid
                with pytest.raises(RuntimeError):
                    gate.verify_device_route(origin, route, expected)


def test_browser_release_gate_rejects_unready_or_wrong_origin_without_login():
    with patch.object(gate.urllib.request, "build_opener") as opener:
        response = opener.return_value.open.return_value.__enter__.return_value
        response.status = 200
        response.geturl.return_value = gate.BROWSER_URLS[0]
        response.headers = {
            "Content-Type": "text/html; charset=utf-8",
            "Cache-Control": "private, no-cache, no-store",
        }
        response.read.return_value = b"<title>Authorize Hookstride CLI</title>CLI authorization"
        gate.verify_browser_page(gate.BROWSER_URLS[0])
        request = opener.return_value.open.call_args.args[0]
        assert request.get_method() == "GET" and request.get_header("Authorization") is None
        response.read.return_value = b"<title>Dashboard</title>"
        with pytest.raises(RuntimeError):
            gate.verify_browser_page(gate.BROWSER_URLS[0])
        with pytest.raises(RuntimeError):
            gate.verify_browser_page("https://other.invalid/cli/authorize")
