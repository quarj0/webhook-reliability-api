from rest_framework.test import APITestCase

from apps.webhooks.models import Account, APIKey, Endpoint, Project


class PaginationTests(APITestCase):
    def setUp(self):
        account = Account.objects.create(name="Acme", slug="acme")
        self.project = Project.objects.create(
            account=account,
            name="Production",
            slug="production",
        )
        _, raw_key = APIKey.issue(project=self.project, name="Test key")
        self.auth = {"HTTP_AUTHORIZATION": f"Bearer {raw_key}"}

    def test_client_limit_is_capped(self):
        Endpoint.objects.bulk_create(
            [
                Endpoint(
                    project=self.project,
                    name=f"Endpoint {index}",
                    url=f"https://example.com/webhooks/{index}",
                )
                for index in range(205)
            ]
        )

        response = self.client.get("/api/v1/endpoints/?limit=1000", **self.auth)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["count"], 205)
        self.assertEqual(len(response.data["results"]), 200)
