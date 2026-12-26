import json
from datetime import timedelta
from unittest.mock import patch
from uuid import uuid4

import httpx
from django.test import TestCase

from apps.alerts.incident_observations import observe_configured_incident_rule
from apps.alerts.models import (
    FailureAlertOutbox,
    FailureAlertRateWindow,
    IncidentAlertOccurrence,
    IncidentAlertRule,
    IncidentAlertState,
)
from tests.test_incident_alert_rules import KIND, RULE, configured, fixture, start_after_now


class IncidentObservationAdapterTests(TestCase):
    def setUp(self):
        self.client, self.project, self.destination, self.member, self.path = fixture()
        self.rule = configured(self.client, self.path)
        config = self.settings(
            GO_DASHBOARD_ORIGIN="http://go-private.example.test",
            GO_DASHBOARD_READ_TOKEN="whdr_"+"a"*64,
        )
        config.enable()
        self.addCleanup(config.disable)

    def receipt(self, rule, end, **fields):
        observed = end + timedelta(seconds=30)
        return {
            "project": str(rule.project_id), "destination": str(rule.destination_id),
            "kind": "http_response_attempt_outcomes_v1",
            "window_start": (end-timedelta(seconds=rule.window_seconds)).isoformat(),
            "window_end": end.isoformat(), "observed_at": observed.isoformat(),
            "served_at": (observed+timedelta(milliseconds=500)).isoformat(),
            "observation_age_ms": 500, "complete": True, "reason": "complete",
            "http_responses": 10, "non_success_responses": 9,
            "receiver_timing_samples": 10, "receiver_p95_us": 900000,
            **fields,
        }

    def observe(self, rule, end, receipt, *, status=200, marker=True, during_read=None):
        seen = []
        def handler(request):
            seen.append(request.url.path)
            self.assertEqual(request.url.path, (
                f"/internal/v2/history/destinations/{rule.destination_id}/incident-observation/"
            ))
            self.assertEqual(request.url.params["end"], str(int(end.timestamp())))
            self.assertEqual(request.url.params["window_seconds"], str(rule.window_seconds))
            self.assertEqual(request.headers["X-Hookstride-Project"], str(rule.project_id))
            self.assertTrue(request.headers["Authorization"].startswith("Bearer whdr_"))
            if during_read:
                during_read()
            headers = {"X-Hookstride-Data-Plane": "go"}
            if marker:
                headers["X-Hookstride-Private-History-V2"] = "1"
            if isinstance(receipt, bytes):
                return httpx.Response(status, headers=headers, content=receipt)
            return httpx.Response(status, headers=headers, json=receipt)
        with httpx.Client(transport=httpx.MockTransport(handler)) as transport, patch(
            "apps.events.go_history._client", transport,
        ):
            result = observe_configured_incident_rule(
                rule.pk, now=end+timedelta(seconds=31),
            )
        self.assertEqual(len(seen), 1)  # No private v1/public fallback.
        return result

    def test_complete_response_rate_opens_once_with_actual_denominator(self):
        end = start_after_now()+timedelta(minutes=1)
        self.assertIsNone(self.observe(self.rule,end,self.receipt(self.rule,end)))
        self.assertIsNone(self.observe(self.rule,end,self.receipt(self.rule,end)))
        second = end+timedelta(minutes=1)
        opened = self.observe(self.rule,second,self.receipt(self.rule,second))
        self.assertEqual((opened.phase,opened.observed_value,opened.sample_count),("opened",9000,10))
        self.assertIsNone(self.observe(self.rule,second,self.receipt(self.rule,second)))
        self.assertEqual(IncidentAlertOccurrence.objects.count(),1)
        self.assertFalse(FailureAlertOutbox.objects.exists())
        self.assertFalse(FailureAlertRateWindow.objects.exists())

    def test_missing_stale_foreign_incomplete_duplicate_receipts_never_advance(self):
        end = start_after_now()+timedelta(minutes=1)
        for invalid in (
            self.receipt(self.rule,end,project=str(uuid4())),
            self.receipt(self.rule,end,destination=str(uuid4())),
            self.receipt(self.rule,end,observed_at=end.isoformat()),
            self.receipt(self.rule,end,complete=False,reason="candidate_limit",
                         http_responses=None,non_success_responses=None,
                         receiver_timing_samples=None,receiver_p95_us=None),
            self.receipt(self.rule,end,http_responses=0,non_success_responses=0,
                         receiver_timing_samples=0,receiver_p95_us=None),
            self.receipt(self.rule,end,http_responses=True),
            self.receipt(self.rule,end,receiver_timing_samples=8),
            json.dumps(self.receipt(self.rule,end)).removesuffix("}").encode()
                + b',"complete":true}',
        ):
            self.assertIsNone(self.observe(self.rule,end,invalid))
        self.assertIsNone(self.observe(self.rule,end,self.receipt(self.rule,end),
                                       status=404,marker=False))
        self.assertIsNone(IncidentAlertState.objects.get(rule=self.rule).last_window_end)
        self.assertFalse(IncidentAlertOccurrence.objects.exists())

    def test_latency_requires_complete_real_timings_and_backlog_has_no_adapter(self):
        latency_path = self.path.replace(KIND,"receiver_p95_ms")
        response = self.client.put(latency_path,{
            **RULE,"enter_threshold":800,"exit_threshold":300,"expected_revision":0,
        },format="json")
        self.assertEqual(response.status_code,201,response.data)
        rule = IncidentAlertRule.objects.get(pk=response.data["rule"]["id"])
        end = start_after_now()+timedelta(minutes=1)
        self.assertIsNone(self.observe(rule,end,self.receipt(
            rule,end,receiver_timing_samples=9,receiver_p95_us=None,
        )))
        self.assertIsNone(IncidentAlertState.objects.get(rule=rule).last_window_end)
        self.assertIsNone(self.observe(rule,end,self.receipt(rule,end,receiver_p95_us=800001)))
        second=end+timedelta(minutes=1)
        opened=self.observe(rule,second,self.receipt(rule,second,receiver_p95_us=800001))
        self.assertEqual(opened.observed_value,801)
        for kind in ("backlog_depth","backlog_age_seconds"):
            response=self.client.put(self.path.replace(KIND,kind),
                                     {**RULE,"expected_revision":0},format="json")
            self.assertEqual(response.status_code,201,response.data)
            with patch("apps.alerts.incident_observations._read") as read:
                self.assertIsNone(observe_configured_incident_rule(response.data["rule"]["id"]))
                read.assert_not_called()

    def test_membership_revocation_during_read_prevents_occurrence(self):
        end=start_after_now()+timedelta(minutes=1)
        self.assertIsNone(self.observe(self.rule,end,self.receipt(self.rule,end)))
        def revoke():
            self.member.is_active=False
            self.member.save(update_fields=["is_active"])
        second=end+timedelta(minutes=1)
        self.assertIsNone(self.observe(self.rule,second,self.receipt(self.rule,second),
                                       during_read=revoke))
        self.assertFalse(IncidentAlertOccurrence.objects.exists())
        with patch("apps.alerts.incident_observations._read") as read:
            self.assertIsNone(observe_configured_incident_rule(self.rule.pk))
            read.assert_not_called()
