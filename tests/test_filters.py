from rest_framework.test import APITestCase

from apps.webhooks.models import Account, APIKey, Project


class EventFilterTests(APITestCase):
    def setUp(self):
        account = Account.objects.create(name="Acme", slug="acme")
        project = Project.objects.create(
            account=account,
            name="Production",
            slug="production",
        )
        _, raw_key = APIKey.issue(project=project, name="Test key")
        self.auth = {"HTTP_AUTHORIZATION": f"Bearer {raw_key}"}

    def test_invalid_endpoint_uuid_filter_returns_400(self):
        response = self.client.get(
            "/api/v1/events/?endpoint=not-a-uuid",
            **self.auth,
        )

        self.assertEqual(response.status_code, 400)
        self.assertIn("endpoint", response.data)
