from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

import httpx
import pytest
from django.test import override_settings

from apps.destinations.payload_preview import GoPreviewUnavailable, _go_preview
from apps.destinations.private_tools_v2 import private_destination_tools_url
from apps.destinations.reachability import ProbeUnavailable, check_destination

BASE = "https://go-private.example.test"
TOKEN = "whdr_" + "a" * 64


@override_settings(GO_DASHBOARD_ORIGIN=BASE, GO_DASHBOARD_READ_TOKEN=TOKEN)
@pytest.mark.parametrize("method", ["GET", "POST"])
def test_old_unmarked_preview_never_advertises_or_retries_operation(method):
    project = SimpleNamespace(id=uuid4(), django_admission_epoch=None)
    calls = []

    def old_binary(request):
        calls.append(request)
        return httpx.Response(404, headers={"X-Hookstride-Data-Plane": "go"})

    with (
        httpx.Client(transport=httpx.MockTransport(old_binary)) as client,
        patch("apps.destinations.payload_preview._GO_PREVIEW_CLIENT", client),
        pytest.raises(GoPreviewUnavailable),
    ):
        _go_preview(project, method)
    assert len(calls) == 1
    assert calls[0].url.path == "/internal/v2/destination-tools/payload-preview/"


@override_settings(
    GO_DESTINATION_PROBE_ORIGIN=BASE,
    GO_DESTINATION_PROBE_SERVICE_TOKEN="whprobe_" + "b" * 64,
    WEBHOOK_EGRESS_PROXY="",
)
def test_old_unmarked_probe_never_performs_second_network_check():
    project = SimpleNamespace(pk=uuid4())
    calls = []

    def old_binary(request):
        calls.append(request)
        return httpx.Response(404, headers={"X-Hookstride-Data-Plane": "go"})

    with (
        httpx.Client(transport=httpx.MockTransport(old_binary)) as client,
        patch("apps.destinations.reachability._client", client),
        pytest.raises(ProbeUnavailable),
    ):
        check_destination(project, "https://example.test/receiver", force=True)
    assert len(calls) == 1
    assert calls[0].url.path == "/internal/v2/destination-tools/reachability/delegated/"


@override_settings(GO_DASHBOARD_ORIGIN=BASE)
def test_private_destination_path_allowlist():
    assert private_destination_tools_url("delivery-preview/") == (
        BASE + "/internal/v2/destination-tools/payload-preview/"
    )
    for path in ("//evil.example", "../replay/", "destination-probes/../events/"):
        with pytest.raises(ValueError):
            private_destination_tools_url(path)
