import json
import secrets
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.utils import timezone

from apps.controlplane.models import AccountMembership, ControlToken, ProjectSubscription
from apps.ingress.models import EventRoute, IncomingSource
from apps.webhooks.models import Account, Endpoint, Project

workspace = Account.objects.create(name="Private rehearsal", slug="private-rehearsal")
project = Project.objects.create(account=workspace, name="Project", slug="project")
user = get_user_model().objects.create_user("rehearsal-developer")
AccountMembership.objects.create(account=workspace, user=user, role="developer")
ProjectSubscription.objects.create(project=project, provider="direct", plan_code="team", status="active")
_, token = ControlToken.issue(user=user, name="Local fixture", expires_at=timezone.now() + timedelta(minutes=15))
signing_secret = secrets.token_hex(32)
source = IncomingSource.objects.create(
    project=project, name="Receiver", provider="custom",
    routing="rules", signing_secret=signing_secret,
)
endpoint = Endpoint.objects.create(project=project, name="Fixture", url="https://receiver.example.test/webhook")
EventRoute.objects.create(source=source, endpoint=endpoint, event_pattern="legacy.*")
print(json.dumps({"project": str(project.pk), "token": token, "source": str(source.pk),
                  "endpoint": str(endpoint.pk), "signing_secret": signing_secret}))
