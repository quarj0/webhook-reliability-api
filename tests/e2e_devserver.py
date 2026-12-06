"""Local CI integration server: disposable database, no external email or webhooks.

Never use this server to handle real traffic or production credentials.
"""

import json
import os
import re
import sys
import time
from datetime import timedelta
from pathlib import Path

import django

# Executing tests/e2e_devserver.py sets sys.path[0] to tests/, not the repo root.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
if os.getenv("DJANGO_DEBUG") != "1" or os.getenv("HOOKSTRIDE_E2E_MODE") != "1":
    raise RuntimeError("Test server requires explicit debug-only CI environment.")
# This fixture accepts events but never runs delivery workers. Do not contact a
# host/production Redis broker or result backend when a callback publishes.
os.environ["CELERY_BROKER_URL"] = "memory://"
os.environ["CELERY_RESULT_BACKEND"] = "cache+memory://"
os.environ.setdefault(
    "WEBHOOK_SIGNING_KEYS", '{"k1":"dGVzdC1vbmx5LW91dGJvdW5kLWtleS1tYXRlcmlhbCE="}'
)
django.setup()

from django.contrib.auth import get_user_model  # noqa: E402
from django.core.exceptions import ValidationError  # noqa: E402
from django.db import connection  # noqa: E402
from django.utils import timezone  # noqa: E402

from apps.controlplane.models import AccountMembership, ControlToken, ProjectSubscription  # noqa: E402
from apps.controlplane.serializers import ControlProjectSerializer  # noqa: E402
from apps.ingress.models import IncomingSource  # noqa: E402
from apps.security import mfa, passwordless  # noqa: E402
from apps.webhooks import serializers as webhook_serializers  # noqa: E402
from apps.webhooks.models import Account, Endpoint, Project  # noqa: E402


def capture_test_code(email, subject, body, *, html=None):
    if not email.endswith("@example.test"):
        raise RuntimeError("CI integration server accepts only example.test mailboxes.")
    match = re.search(r"code is ([0-9]{8})\b", body)
    if match is None:
        raise RuntimeError("Missing test verification code.")
    target = Path(os.environ["HOOKSTRIDE_E2E_CODE_FILE"])
    target.write_text(json.dumps({"email": email, "code": match.group(1)}))
    target.chmod(0o600)


def test_receiver_only(url):
    if url != "https://receiver.example.test/webhook":
        raise ValidationError("Only the example.test fixture receiver is allowed.")


serialize_project = ControlProjectSerializer.to_representation


def project_with_fixture_probe(self, project):
    data = serialize_project(self, project)
    # Chromium mocks the probe for this disposable project; never contact a receiver.
    if project.slug == "support-first":
        data["destination_reachability"] = True
        data["event_api_origin"] = "https://api-dev.example.test/go"
    return data


passwordless._mail = capture_test_code
webhook_serializers.validate_public_webhook_url = test_receiver_only
ControlProjectSerializer.to_representation = project_with_fixture_probe

def create_route_preview_fixture():
    if connection.vendor != "sqlite":
        raise RuntimeError("Routing proof only supports the disposable SQLite integration database.")
    workspace, _ = Account.objects.get_or_create(slug="routing-preview-proof", defaults={"name": "Routing proof"})
    project, _ = Project.objects.get_or_create(account=workspace, slug="proof", defaults={"name": "Routing preview proof"})
    user, _ = get_user_model().objects.get_or_create(
        username="routing-preview-proof", defaults={"email": "routing-preview-proof@example.test"},
    )
    AccountMembership.objects.get_or_create(account=workspace, user=user, defaults={"role": "owner"})
    ProjectSubscription.objects.update_or_create(
        project=project, defaults={"provider": "direct", "plan_code": "team", "status": "active"},
    )
    source, _ = IncomingSource.objects.get_or_create(
        project=project, name="Typed CI source",
        defaults={"provider": "custom", "routing": "rules", "signing_secret": "synthetic-ci-inbound-secret"},
    )
    endpoint, _ = Endpoint.objects.get_or_create(
        project=project, name="CI payload receiver",
        defaults={"url": "https://receiver.example.test/webhook"},
    )
    # Privileged control requests require a confirmed device as well as a verified token.
    if not mfa.has_mfa(user):
        _, secret = mfa.start_enrollment(user)
        mfa.check_code(user, mfa._totp(secret, int(time.time()) // 30), enrolling=True)
    token, raw = ControlToken.issue(
        user=user, name="Disposable routing test", expires_at=timezone.now() + timedelta(minutes=15),
        mfa_verified=True,
    )
    path = Path(os.environ["HOOKSTRIDE_E2E_CODE_FILE"] + ".routing-proof")
    with open(path, "w", opener=lambda p, f: os.open(p, f, 0o600)) as handle:
        json.dump({
            "project": str(project.pk), "source": str(source.pk), "destination": str(endpoint.pk),
            "token": raw, "expires": token.expires_at.isoformat(),
            "signing_secret": source.get_signing_secret(),
        }, handle)


if __name__ == "__main__":
    create_route_preview_fixture()

    from django.core.management import execute_from_command_line

    execute_from_command_line(["manage.py", "runserver", "127.0.0.1:8765", "--noreload"])
