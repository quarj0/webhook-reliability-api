from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

import httpx
import pytest
from django.test import override_settings
from rest_framework.exceptions import NotFound

from apps.events.go_history import GoHistoryUnavailable, _read, private_history_v2_url

TOKEN = "whdr_" + "a" * 64
BASE = "http://go-private.example.test"
GO = {"X-Hookstride-Data-Plane": "go"}
V2 = {**GO, "X-Hookstride-Private-History-V2": "1"}


@override_settings(GO_DASHBOARD_ORIGIN=BASE, GO_DASHBOARD_READ_TOKEN=TOKEN)
@pytest.mark.parametrize("old_binary", [True, False])
def test_mixed_version_private_history_requires_exact_scope_and_only_read_fallback(old_binary):
    project = SimpleNamespace(id=uuid4(), django_admission_epoch=None)
    calls = []

    def handler(request):
        assert request.method == "GET"
        assert request.headers["Authorization"] == f"Bearer {TOKEN}"
        assert request.headers["X-Hookstride-Project"] == str(project.id)
        assert request.url.params["preview"] == "1"
        calls.append(request.url.path)
        if old_binary and request.url.path.startswith("/internal"):
            return httpx.Response(404, headers=GO)
        return httpx.Response(200, headers=GO if old_binary else V2, json={"results": []})

    with (
        httpx.Client(transport=httpx.MockTransport(handler)) as client,
        patch("apps.events.go_history._client", client),
    ):
        assert _read(project, "events/", {"preview": "1"}) == {"results": []}
    assert calls == ["/internal/v2/history/events/"] + (
        ["/api/v1/events/"] if old_binary else []
    )


@override_settings(GO_DASHBOARD_ORIGIN=BASE, GO_DASHBOARD_READ_TOKEN=TOKEN)
@pytest.mark.parametrize(("status", "headers", "expected"), [
    (404, V2, NotFound),
    (404, {**GO, "X-Hookstride-Private-History-V2": "2"}, GoHistoryUnavailable),
    (404, {**GO, "X-Hookstride-Private-History-V2": ""}, GoHistoryUnavailable),
    (404, [*V2.items(), ("X-Hookstride-Private-History-V2", "1")], GoHistoryUnavailable),
    (401, V2, GoHistoryUnavailable),
    (403, GO, GoHistoryUnavailable),
    (503, GO, GoHistoryUnavailable),
    (404, {}, GoHistoryUnavailable),
    (200, GO, GoHistoryUnavailable),
])
def test_no_fallback_after_authority_failure_or_implemented_missing(status, headers, expected):
    project = SimpleNamespace(id=uuid4(), django_admission_epoch=None)
    calls = []

    def handler(request):
        calls.append(request.url.path)
        return httpx.Response(status, headers=headers, json={})

    with (
        httpx.Client(transport=httpx.MockTransport(handler)) as client,
        patch("apps.events.go_history._client", client),
        pytest.raises(expected),
    ):
        _read(project, f"events/{uuid4()}/", event=True)
    assert len(calls) == 1 and calls[0].startswith("/internal/v2/history/events/")


@override_settings(GO_DASHBOARD_ORIGIN=BASE)
def test_private_history_url_accepts_only_known_read_routes():
    assert private_history_v2_url("stats/") == BASE + "/internal/v2/history/stats/"
    for path in ("events/../replay/", "dashboard/replay/", "api/v2/events/", "//elsewhere/"):
        with pytest.raises(ValueError):
            private_history_v2_url(path)

@override_settings(GO_DASHBOARD_ORIGIN=BASE, GO_DASHBOARD_READ_TOKEN=TOKEN)
@pytest.mark.parametrize("marker", ["1", "2", ""])
def test_legacy_fallback_rejects_any_unexpected_canonical_marker(marker):
    project = SimpleNamespace(id=uuid4(), django_admission_epoch=None)
    calls = []

    def handler(request):
        calls.append(request.url.path)
        if len(calls) == 1:
            return httpx.Response(404, headers=GO)
        return httpx.Response(
            200, headers={**GO, "X-Hookstride-Private-History-V2": marker}, json={},
        )

    with (
        httpx.Client(transport=httpx.MockTransport(handler)) as client,
        patch("apps.events.go_history._client", client),
        pytest.raises(GoHistoryUnavailable),
    ):
        _read(project, "events/")
    assert calls == ["/internal/v2/history/events/", "/api/v1/events/"]
