"""Destination-specific delivery contracts: isolation, encryption, retries and formats."""

from unittest.mock import Mock

from django.test import override_settings
from rest_framework.test import APITestCase

from apps.ingress.models import (
    EndpointDeliveryContract,
)
from apps.webhooks.models import Account, APIKey, Endpoint, Project

KEY = "YWFhYWFhYWFhYWFhYWFhYWFhYWFhYWFhYWFhYWFhYWE="


@override_settings(WEBHOOK_INGRESS_ENABLED=True, WEBHOOK_INGRESS_ENCRYPTION_KEY=KEY)
class DestinationContractTests(APITestCase):
    def setUp(self):
        account = Account.objects.create(name="Example", slug="contract-example")
        self.project = Project.objects.create(
            account=account, name="Production", slug="prod"
        )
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








    @override_settings(WEBHOOK_INGRESS_ENABLED=False)
    def test_feature_off_hides_contract_api(self):
        self.assertEqual(self.client.get(self.url(), **self.auth).status_code, 404)
