"""Local CI integration server: disposable database, no external email or webhooks.

Never use this server to handle real traffic or production credentials.
"""

import json
import os
import re
import sys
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

from django.core.exceptions import ValidationError  # noqa: E402

from apps.controlplane.serializers import ControlProjectSerializer  # noqa: E402
from apps.security import passwordless  # noqa: E402
from apps.webhooks import serializers as webhook_serializers  # noqa: E402


def capture_test_code(email, subject, body, *, html=None, invitation=False):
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
    dashboard_fixture_name = "Staging" + "UnbrokenProjectName" * 5
    if project.slug == "support-first" or project.name == dashboard_fixture_name:
        data["destination_reachability"] = True
        data["destination_live_url_check"] = True
        data["destination_reachability_required"] = True
        data["event_api_origin"] = "https://api-dev.example.test/go"
    return data


passwordless._mail = capture_test_code
webhook_serializers.validate_public_webhook_url = test_receiver_only
ControlProjectSerializer.to_representation = project_with_fixture_probe

if __name__ == "__main__":
    from django.core.management import execute_from_command_line

    execute_from_command_line(["manage.py", "runserver", "127.0.0.1:8765", "--noreload"])
