from types import SimpleNamespace
from uuid import UUID

from django.test import SimpleTestCase, override_settings

from apps.destinations.reachability import probe_enabled


DELIVERY_PROJECT = UUID(int=1)
HISTORY_PROJECT = UUID(int=2)
PROBE_TOKEN = "whdr_" + "1" * 64


@override_settings(
    GO_DESTINATION_PROBE_ORIGIN="http://probe.internal",
    GO_DELIVERY_PROJECT_ID=str(DELIVERY_PROJECT),
    GO_DASHBOARD_PROJECT_ID=str(HISTORY_PROJECT),
    GO_DASHBOARD_READ_TOKEN=PROBE_TOKEN,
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
