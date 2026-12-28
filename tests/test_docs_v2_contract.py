"""Public documentation must use the mounted canonical route and credential families."""

import re
from pathlib import Path

from django.urls import resolve

from apps.billing.catalog_api import public_billing_catalog
from apps.controlplane.authentication import ControlPlaneTokenAuthentication
from apps.ingress.registration import V2RegisterReferenceView
from config.docs import get_catalog


def test_v2_documentation_matches_current_control_and_go_routes():
    root = Path(__file__).resolve().parent.parent
    catalog = get_catalog()
    go = (root / "dataplane/http.go").read_text()
    # Only public v2 registrations count, not similarly named private Go v1 routes.
    assert 'strings.Replace(path, "/api/v1/", "/api/v2/", 1)' in go
    scoped_routes = {
        (method, path.replace("/api/v1/", "/api/v2/", 1).replace("{$}", ""))
        for method, path in re.findall(r'projectRoute\("([A-Z]+)", "(/api/v1/[^" ]+)"', go)
    }
    explicit = {
        (method, path.replace("{$}", ""))
        for method, path in re.findall(r'mux\.HandleFunc\("([A-Z]+) (/api/v2/[^" ]+)"', go)
    }
    assert catalog["version"] == "v2"
    for endpoint in catalog["endpoints"]:
        path, method, auth = (endpoint[key] for key in ("path", "method", "auth"))
        assert "/v1/" not in path
        if path.startswith("/api/v2/"):
            assert (method, path) in scoped_routes | explicit, (method, path)
            public_go = {"/api/v2/health/", "/api/v2/sources/catalog/"}
            assert auth == ("none" if path in public_go else "project"), path
            continue
        assert path.startswith("/control/v2/"), path
        concrete = re.sub(r"\{[^}]+\}", "00000000-0000-4000-8000-000000000001", path)
        callback = resolve(concrete).func
        if path == "/control/v2/billing/catalog/":
            assert method == "GET" and auth == "none"
            assert callback is public_billing_catalog
            continue
        view = callback.cls
        assert hasattr(view, method.lower()), (method, path)
        if auth == "control":
            assert ControlPlaneTokenAuthentication in view.authentication_classes, path
        elif auth == "registration":
            assert method == "POST" and path == "/control/v2/incoming/register-reference/"
            assert view is V2RegisterReferenceView and tuple(view.authentication_classes) == ()
            assert set(endpoint["body"]) == {"reference"}
        else:
            assert auth == "none" and path.startswith("/control/v2/auth/"), path
        if path.endswith("/destinations/{destination_id}/delivery/"):
            assert method in {"GET", "POST"} and auth == "control"
        if path.endswith("/incoming/route-lifecycle/{route_id}/"):
            assert method in {"PATCH", "DELETE"} and "expected_revision" in endpoint["body"]

    documented = {(row["method"], row["path"]) for row in catalog["endpoints"]}
    assert len(documented) == len(catalog["endpoints"])
    assert ("POST", "/control/v2/projects/{project_id}/destinations/") in documented
    assert ("POST", "/api/v2/events/") in documented
    assert ("GET", "/control/v2/projects/{project_id}/incoming/route-lifecycle/") in documented
    assert ("POST", "/control/v2/incoming/register-reference/") in documented
    detail = "/control/v2/projects/{project_id}/incoming/bindings/{binding_id}/"
    assert ("DELETE", detail) in documented
