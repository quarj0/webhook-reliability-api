"""Destination-specific delivery contracts: isolation, encryption, retries and formats."""

import hashlib
import hmac
import json
import time
from unittest.mock import Mock, patch

from django.test import override_settings
from rest_framework.test import APITestCase

from apps.ingress.delivery_contracts import InvalidDeliveryContract, render_body
from apps.ingress.models import (
    EndpointDeliveryContract,
    EventDeliverySnapshot,
    EventRoute,
    IncomingSource,
)
from apps.webhooks.models import Account, APIKey, Endpoint, Event, Project
from apps.webhooks.tasks import deliver_event
from tests.project_fixtures import grant_test_team

KEY = "YWFhYWFhYWFhYWFhYWFhYWFhYWFhYWFhYWFhYWFhYWE="


@override_settings(WEBHOOK_INGRESS_ENABLED=True, WEBHOOK_INGRESS_ENCRYPTION_KEY=KEY)
class DestinationContractTests(APITestCase):
    def setUp(self):
        account = Account.objects.create(name="Example", slug="contract-example")
        self.project = Project.objects.create(
            account=account, name="Production", slug="prod"
        )
        grant_test_team(account, self.project)
        _, raw_key = APIKey.issue(project=self.project, name="Test")
        self.auth = {"HTTP_AUTHORIZATION": f"Bearer {raw_key}"}
        self.endpoint = Endpoint.objects.create(
            project=self.project, name="VoteEasy", url="https://vote.example/webhook"
        )
        self.marketlift = Endpoint.objects.create(
            project=self.project,
            name="Marketlift",
            url="https://market.example/webhook",
        )
        other = Account.objects.create(name="Other", slug="contract-other")
        outside = Project.objects.create(account=other, name="Other", slug="other")
        self.outside = Endpoint.objects.create(
            project=outside, name="Private", url="https://other.example/webhook"
        )

    def url(self, endpoint=None):
        target = endpoint or self.endpoint
        return f"/api/v1/destinations/{target.id}/delivery/"

    def set_success(self, stream):
        response = Mock(status_code=200, headers={})
        response.iter_bytes.return_value = [b"ok"]
        stream.return_value.__enter__.return_value = response

    def test_default_contract_does_not_change_existing_destinations(self):
        response = self.client.get(self.url(), **self.auth)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["payload_format"], "envelope")
        self.assertEqual(response.data["auth_mode"], "signed")
        self.assertFalse(EndpointDeliveryContract.objects.exists())

    def test_cross_tenant_credentials_and_config_are_not_disclosed(self):
        self.assertEqual(
            self.client.get(self.url(self.outside), **self.auth).status_code, 404
        )
        self.assertEqual(
            self.client.put(
                self.url(self.outside),
                {"payload_format": "raw"},
                format="json",
                **self.auth,
            ).status_code,
            404,
        )
        self.assertEqual(self.client.get(self.url()).status_code, 401)

    def test_token_encrypted_and_not_echoed_by_api(self):
        response = self.client.put(
            self.url(),
            {
                "payload_format": "mapped",
                "field_map": {
                    "action": "event.type",
                    "details.reference": "payload.data.reference",
                    "application": {"const": "voteeasy"},
                },
                "auth_mode": "bearer",
                "credential": "destination-private-token",
            },
            format="json",
            **self.auth,
        )
        self.assertEqual(response.status_code, 200, response.data)
        self.assertNotIn("credential", response.data)
        self.assertNotIn("credential_ciphertext", response.data)
        self.assertTrue(response.data["credential_configured"])
        contract = EndpointDeliveryContract.objects.get(endpoint=self.endpoint)
        self.assertTrue(contract.credential_ciphertext.startswith("enc:v1:"))
        self.assertNotIn("destination-private-token", contract.credential_ciphertext)
        self.assertEqual(contract.get_credential(), "destination-private-token")
        self.assertNotIn(
            "destination-private-token",
            str(self.client.get(self.url(), **self.auth).data),
        )

    def test_mapping_rejects_scripts_prototype_keys_and_oversized_formats(self):
        for mapping in (
            {"__proto__.admin": {"const": True}},
            {"status": "payload.__proto__.admin"},
            {"status": "__import__(os).system"},
            {"a": "event.type", "a.b": "event.id"},
            {"a": {"expr": "payload.data"}},
        ):
            response = self.client.put(
                self.url(),
                {"payload_format": "mapped", "field_map": mapping},
                format="json",
                **self.auth,
            )
            self.assertEqual(response.status_code, 400, mapping)
        self.assertFalse(EndpointDeliveryContract.objects.exists())

    def test_invalid_field_map_does_not_disclose_exception_or_store_contract(self):
        with patch("apps.ingress.serializers.validate_field_map",
                   side_effect=InvalidDeliveryContract("INTERNAL fixture secret")):
            response = self.client.put(
                self.url(), {"payload_format": "mapped", "field_map": {"foo": "event.id"}},
                format="json", **self.auth,
            )
        self.assertEqual(response.status_code, 400, response.data)
        self.assertIn("field_map", response.data)
        self.assertNotIn("INTERNAL", str(response.data))
        self.assertFalse(EndpointDeliveryContract.objects.exists())
        response = self.client.put(
            self.url(),
            '{"payload_format":"mapped","field_map":{"foo":{"const":1e309}}}',
            content_type="application/json", **self.auth,
        )
        self.assertEqual(response.status_code, 400, response.data)
        self.assertIn("field_map", response.data)
        self.assertFalse(EndpointDeliveryContract.objects.exists())

    def test_authentication_requires_a_token_and_can_be_cleared(self):
        missing = self.client.put(
            self.url(),
            {"auth_mode": "api_key"},
            format="json",
            **self.auth,
        )
        self.assertEqual(missing.status_code, 400)
        supplied = self.client.put(
            self.url(),
            {"auth_mode": "api_key", "credential": "api-secret"},
            format="json",
            **self.auth,
        )
        self.assertEqual(supplied.status_code, 200)
        removed = self.client.patch(
            self.url(),
            {"auth_mode": "signed"},
            format="json",
            **self.auth,
        )
        self.assertEqual(removed.status_code, 200)
        self.assertFalse(removed.data["credential_configured"])

    @patch("apps.webhooks.tasks.validate_public_webhook_url")
    @patch("apps.webhooks.tasks.stream_delivery")
    def test_different_apps_receive_their_own_payload_and_auth(self, stream, validate):
        self.set_success(stream)
        vote_map = {
            "subscription.action": "event.type",
            "subscription.reference": "payload.data.reference",
            "application": {"const": "VoteEasy"},
        }
        self.client.put(
            self.url(),
            {
                "payload_format": "mapped",
                "field_map": vote_map,
                "auth_mode": "bearer",
                "credential": "vote-token",
            },
            format="json",
            **self.auth,
        )
        self.client.put(
            self.url(self.marketlift),
            {
                "payload_format": "raw",
                "auth_mode": "api_key",
                "credential": "market-token",
            },
            format="json",
            **self.auth,
        )
        payload = {"data": {"reference": "ORDER-123"}, "event": "charge.success"}
        vote_event = Event.objects.create(
            endpoint=self.endpoint, event_type="charge.success", payload=payload
        )
        market_event = Event.objects.create(
            endpoint=self.marketlift, event_type="charge.success", payload=payload
        )
        deliver_event.run(str(vote_event.id))
        deliver_event.run(str(market_event.id))

        vote = stream.call_args_list[0].kwargs
        market = stream.call_args_list[1].kwargs
        self.assertEqual(
            json.loads(vote["content"]),
            {
                "subscription": {
                    "action": "charge.success",
                    "reference": "ORDER-123",
                },
                "application": "VoteEasy",
            },
        )
        self.assertEqual(json.loads(market["content"]), payload)
        self.assertEqual(vote["headers"]["Authorization"], "Bearer vote-token")
        self.assertNotIn("X-Api-Key", vote["headers"])
        self.assertEqual(market["headers"]["X-Api-Key"], "market-token")
        self.assertNotIn("Authorization", market["headers"])
        self.assertTrue(vote["headers"]["X-Webhook-Signature"].startswith("v1="))
        self.assertTrue(market["headers"]["X-Webhook-Signature"].startswith("v1="))
        self.assertEqual(EventDeliverySnapshot.objects.count(), 2)

    @patch("apps.webhooks.tasks.validate_public_webhook_url")
    @patch("apps.webhooks.tasks.stream_delivery")
    def test_retry_keeps_first_delivery_shape_after_contract_update(
        self, stream, validate
    ):
        response = Mock(status_code=503, headers={})
        response.iter_bytes.return_value = [b"try again"]
        stream.return_value.__enter__.return_value = response
        self.client.put(
            self.url(),
            {"payload_format": "raw"},
            format="json",
            **self.auth,
        )
        event = Event.objects.create(
            endpoint=self.endpoint,
            event_type="subscription.renewed",
            payload={"account": "acct_42"},
        )
        deliver_event.run(str(event.id))
        first = stream.call_args.kwargs["content"]
        self.client.patch(
            self.url(),
            {"payload_format": "envelope"},
            format="json",
            **self.auth,
        )
        Event.objects.filter(id=event.id).update(next_attempt_at=None)
        self.set_success(stream)
        deliver_event.run(str(event.id))
        second = stream.call_args.kwargs["content"]
        self.assertEqual(first, second)
        self.assertEqual(json.loads(second), {"account": "acct_42"})
        self.assertEqual(
            EventDeliverySnapshot.objects.get(event=event).payload_format, "raw"
        )

    def test_direct_renderer_rejects_unbounded_mappings(self):
        event = Event.objects.create(
            endpoint=self.endpoint, event_type="check", payload={"value": 12}
        )
        with self.assertRaises(InvalidDeliveryContract):
            render_body(event, "mapped", {"status": "payload.not.valid[0]"})

    @patch("apps.webhooks.tasks.validate_public_webhook_url")
    @patch("apps.webhooks.tasks.stream_delivery")
    def test_default_shape_is_frozen_before_a_contract_is_added(self, stream, validate):
        event = Event.objects.create(
            endpoint=self.endpoint, event_type="check", payload={"value": 12}
        )
        response = Mock(status_code=503, headers={})
        response.iter_bytes.return_value = [b"retry"]
        stream.return_value.__enter__.return_value = response
        deliver_event.run(str(event.id))
        first = stream.call_args.kwargs["content"]

        EndpointDeliveryContract.objects.create(endpoint=self.endpoint, payload_format="raw")
        Event.objects.filter(pk=event.pk).update(next_attempt_at=None)
        self.set_success(stream)
        deliver_event.run(str(event.id))

        self.assertEqual(stream.call_args.kwargs["content"], first)
        self.assertIn("id", json.loads(first))

    @patch("apps.webhooks.tasks.validate_public_webhook_url")
    @patch("apps.webhooks.tasks.stream_delivery")
    def test_saved_shape_survives_contract_deletion_and_feature_pause(self, stream, validate):
        for feature_enabled in (True, False):
            with self.subTest(feature_enabled=feature_enabled):
                contract = EndpointDeliveryContract.objects.create(
                    endpoint=self.endpoint, payload_format="raw"
                )
                event = Event.objects.create(
                    endpoint=self.endpoint, event_type="check", payload={"value": 12}
                )
                response = Mock(status_code=503, headers={})
                response.iter_bytes.return_value = [b"retry"]
                stream.return_value.__enter__.return_value = response
                deliver_event.run(str(event.id))
                first = stream.call_args.kwargs["content"]
                contract.delete()
                Event.objects.filter(pk=event.pk).update(next_attempt_at=None)
                self.set_success(stream)
                with override_settings(WEBHOOK_INGRESS_ENABLED=feature_enabled):
                    deliver_event.run(str(event.id))
                self.assertEqual(stream.call_args.kwargs["content"], first)
                self.assertEqual(json.loads(first), {"value": 12})

    @patch("apps.webhooks.tasks.validate_public_webhook_url")
    @patch("apps.webhooks.tasks.stream_delivery")
    def test_removing_or_changing_auth_cannot_downgrade_an_existing_retry(self, stream, validate):
        for remove in (True, False):
            with self.subTest(remove=remove):
                contract = EndpointDeliveryContract(endpoint=self.endpoint, auth_mode="bearer")
                contract.set_credential("original-bearer-token")
                contract.save()
                event = Event.objects.create(
                    endpoint=self.endpoint, event_type="check", payload={"value": 12}
                )
                response = Mock(status_code=503, headers={})
                response.iter_bytes.return_value = [b"retry"]
                stream.return_value.__enter__.return_value = response
                deliver_event.run(str(event.id))
                if remove:
                    contract.delete()
                else:
                    contract.auth_mode = "api_key"
                    contract.set_credential("new-api-key")
                    contract.save()
                Event.objects.filter(pk=event.pk).update(next_attempt_at=None)
                stream.reset_mock()
                self.set_success(stream)
                deliver_event.run(str(event.id))
                event.refresh_from_db()
                self.assertEqual(event.status, Event.Status.FAILED)
                self.assertIsNone(event.delivery_lease_id)
                self.assertEqual(event.attempt_count, 1)
                stream.assert_not_called()
                EndpointDeliveryContract.objects.filter(endpoint=self.endpoint).delete()

    @patch("apps.ingress.views.deliver_event.delay")
    @patch("apps.webhooks.tasks.validate_public_webhook_url")
    @patch("apps.webhooks.tasks.stream_delivery")
    def test_one_verified_sender_can_deliver_to_different_application_contracts(
        self, stream, validate, enqueue
    ):
        source = IncomingSource.objects.create(
            project=self.project,
            name="Shared sender",
            provider="custom",
            routing="rules",
            signing_secret="shared-source-signing-secret",
        )
        EventRoute.objects.create(source=source, endpoint=self.endpoint)
        EventRoute.objects.create(source=source, endpoint=self.marketlift)
        self.client.put(
            self.url(),
            {
                "payload_format": "mapped",
                "field_map": {
                    "reference": "payload.data.reference",
                    "event": "event.type",
                },
            },
            format="json",
            **self.auth,
        )
        self.client.put(
            self.url(self.marketlift),
            {"payload_format": "raw"},
            format="json",
            **self.auth,
        )
        payload = {
            "id": "sub-renewal-1",
            "type": "subscription.renewed",
            "data": {"reference": "sub_123", "status": "active"},
        }
        body = json.dumps(payload, separators=(",", ":")).encode()
        timestamp = str(int(time.time()))
        signature = hmac.new(
            source.get_signing_secret().encode(),
            timestamp.encode() + b"." + body,
            hashlib.sha256,
        ).hexdigest()
        with self.captureOnCommitCallbacks(execute=True):
            result = self.client.post(
                f"/ingest/v1/{source.id}/",
                body,
                content_type="application/json",
                HTTP_X_WEBHOOK_TIMESTAMP=timestamp,
                HTTP_X_WEBHOOK_SIGNATURE=f"sha256={signature}",
            )
        self.assertEqual(result.status_code, 200, result.data)
        self.assertEqual(result.data["routed"], 2)
        self.assertEqual(Event.objects.count(), 2)
        self.assertEqual(enqueue.call_count, 2)

        def receiver(code):
            response = Mock(status_code=code, headers={})
            response.iter_bytes.return_value = [b"ok" if code == 200 else b"error"]
            stream.return_value.__enter__.return_value = response

        receiver(200)
        event_a = Event.objects.get(endpoint=self.endpoint)
        deliver_event.run(str(event_a.id))
        vote_content = json.loads(stream.call_args.kwargs["content"])
        self.assertEqual(
            vote_content,
            {
                "reference": "sub_123",
                "event": "subscription.renewed",
            },
        )
        receiver(400)
        event_b = Event.objects.get(endpoint=self.marketlift)
        deliver_event.run(str(event_b.id))
        self.assertEqual(json.loads(stream.call_args.kwargs["content"]), payload)
        event_a.refresh_from_db()
        event_b.refresh_from_db()
        self.assertEqual(event_a.status, Event.Status.DELIVERED)
        self.assertEqual(event_b.status, Event.Status.FAILED)

    @override_settings(WEBHOOK_INGRESS_ENABLED=False)
    def test_feature_off_hides_contract_api(self):
        self.assertEqual(self.client.get(self.url(), **self.auth).status_code, 404)
