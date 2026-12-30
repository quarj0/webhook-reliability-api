from django.conf import settings
from django.test import SimpleTestCase

from apps.alerts.policy import workspace_limits


class WorkspaceAlertDefaultsTests(SimpleTestCase):
    def test_deployment_settings_do_not_define_customer_alert_ceilings(self):
        self.assertFalse(hasattr(settings, "HOOKSTRIDE_WORKSPACE_ALERTS_PER_HOUR"))
        self.assertFalse(hasattr(settings, "HOOKSTRIDE_WORKSPACE_ALERTS_PER_MONTH"))
        self.assertEqual(workspace_limits(paid=True), (None, None))
        self.assertEqual(workspace_limits(paid=False), (1, None))
