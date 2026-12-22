from types import SimpleNamespace
from unittest.mock import patch
from uuid import UUID

import httpx
from django.test import SimpleTestCase, override_settings

from apps.destinations.reachability import (
    ProbeUnavailable,
    check_destination,
    legacy_probe_enabled,
    probe_enabled,
    probe_required,
    require_reachable_destination,
)

DELIVERY_PROJECT = UUID(int=1)
HISTORY_PROJECT = UUID(int=2)
PROBE_TOKEN = "whdr_" + "1" * 64


@override_settings(
    WEBHOOK_EGRESS_PROXY="",
    GO_DESTINATION_PROBE_ORIGIN="http://probe.internal",
    GO_DELIVERY_PROJECT_ID=str(DELIVERY_PROJECT),
    GO_DASHBOARD_PROJECT_ID=str(HISTORY_PROJECT),
    GO_DASHBOARD_READ_TOKEN=PROBE_TOKEN,
    GO_DESTINATION_PROBE_SERVICE_TOKEN="",
)
class DestinationProbeAvailabilityTests(SimpleTestCase):
    def test_delivery_project_does_not_need_go_history(self):
        self.assertTrue(probe_enabled(SimpleNamespace(pk=DELIVERY_PROJECT)))

    def test_history_project_does_not_borrow_probe_credentials(self):
        self.assertFalse(probe_enabled(SimpleNamespace(pk=HISTORY_PROJECT)))

    @override_settings(GO_DASHBOARD_READ_TOKEN="")
    def test_unconfigured_credential_is_not_advertised(self):
        self.assertFalse(probe_enabled(SimpleNamespace(pk=DELIVERY_PROJECT)))

    @override_settings(GO_DESTINATION_PROBE_ORIGIN="")
    def test_unconfigured_service_is_not_advertised(self):
        self.assertFalse(probe_enabled(SimpleNamespace(pk=DELIVERY_PROJECT)))


    @override_settings(GO_DESTINATION_PROBE_SERVICE_TOKEN="whprobe_" + "2" * 64)
    def test_nonpilot_live_check_does_not_use_history_credentials_or_gate_saves(self):
        project = SimpleNamespace(pk=HISTORY_PROJECT)
        url = "https://example.com/receiver"
        with patch("apps.destinations.reachability._client.post") as post:
            post.return_value = httpx.Response(
                200, headers={
                    "X-Hookstride-Data-Plane": "go",
                    "X-Hookstride-Private-Destination-Tools-V2": "1",
                },
                json={"reachable": False, "status": 307},
                request=httpx.Request("POST", "http://probe.internal"),
            )
            self.assertTrue(probe_enabled(project))
            require_reachable_destination(project, url)
            post.assert_not_called()
            self.assertEqual(
                check_destination(project, url, force=True),
                {"reachable": False, "status": 307},
            )
            post.assert_called_once_with(
                "http://probe.internal/internal/v2/destination-tools/reachability/delegated/",
                headers={
                    "Authorization": "Bearer whprobe_" + "2" * 64,
                    "X-Hookstride-Project": str(HISTORY_PROJECT),
                },
                json={"url": url},
            )

    @override_settings(GO_DESTINATION_PROBE_SERVICE_TOKEN=PROBE_TOKEN)
    def test_history_credential_cannot_be_used_as_service_credential(self):
        self.assertFalse(probe_enabled(SimpleNamespace(pk=HISTORY_PROJECT)))


    @override_settings(
        WEBHOOK_EGRESS_PROXY="http://egress:3128",
        GO_DESTINATION_PROBE_ORIGIN="",
        GO_DASHBOARD_READ_TOKEN="",
    )
    def test_nonpilot_live_check_needs_no_go_config_and_does_not_gate_save(self):
        from apps.destinations.filtered_probe import _envelope

        project = SimpleNamespace(pk=HISTORY_PROJECT)
        url = "https://example.com/receiver?opaque=fixture-only"
        self.assertTrue(probe_enabled(project))
        self.assertFalse(legacy_probe_enabled(project))
        self.assertFalse(probe_required(project))
        with patch("apps.destinations.reachability.probe_destination_url.apply_async") as submit:
            require_reachable_destination(project, url)
            submit.assert_not_called()
            submit.return_value.get.return_value = {
                "available": True, "reachable": True, "status": 204,
            }
            self.assertEqual(
                check_destination(project, url, force=True),
                {"reachable": True, "status": 204},
            )
            sealed = submit.call_args.kwargs["args"][0]
            self.assertNotIn("fixture-only", sealed)
            self.assertEqual(_envelope().decrypt(sealed.encode()).decode(), url)
            submit.return_value.get.return_value = {"available": False}
            with self.assertRaises(ProbeUnavailable):
                check_destination(project, url, force=True)
