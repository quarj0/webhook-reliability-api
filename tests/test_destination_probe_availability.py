from types import SimpleNamespace
from unittest.mock import patch
from uuid import UUID

import httpx
from django.test import SimpleTestCase, override_settings

from apps.destinations.reachability import (
    check_destination,
    probe_enabled,
    require_reachable_destination,
)

DELIVERY_PROJECT = UUID(int=1)
HISTORY_PROJECT = UUID(int=2)
PROBE_TOKEN = "whdr_" + "1" * 64


@override_settings(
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
                200, headers={"X-Hookstride-Data-Plane": "go"},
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
                "http://probe.internal/api/v1/destination-probes/delegated/",
                headers={
                    "Authorization": "Bearer whprobe_" + "2" * 64,
                    "X-Hookstride-Project": str(HISTORY_PROJECT),
                },
                json={"url": url},
            )

    @override_settings(GO_DESTINATION_PROBE_SERVICE_TOKEN=PROBE_TOKEN)
    def test_history_credential_cannot_be_used_as_service_credential(self):
        self.assertFalse(probe_enabled(SimpleNamespace(pk=HISTORY_PROJECT)))
