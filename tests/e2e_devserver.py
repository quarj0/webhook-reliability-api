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

from apps.destinations import reachability  # noqa: E402
from apps.security import account_erasure_api, passwordless  # noqa: E402
from apps.webhooks import serializers as webhook_serializers  # noqa: E402


def capture_test_code(email, subject, body, *, html=None):
    if not email.endswith("@example.test"):
        raise RuntimeError("CI integration server accepts only example.test mailboxes.")
    if (
        os.getenv("HOOKSTRIDE_E2E_ERASURE") == "1"
        and subject == "Confirm your Hookstride account deletion"
    ):
        target = Path(os.environ["HOOKSTRIDE_E2E_CODE_FILE"])
        target.write_text(json.dumps({"email": email, "deletion_link": body.splitlines()[-1]}))
        target.chmod(0o600)
        return
    match = re.search(r"code is ([A-Z2-9]{8})", body)
    if match is None:
        raise RuntimeError("Missing test verification code.")
    target = Path(os.environ["HOOKSTRIDE_E2E_CODE_FILE"])
    target.write_text(json.dumps({"email": email, "code": match.group(1)}))
    target.chmod(0o600)


def test_receiver_only(url):
    if url != "https://receiver.example.test/webhook":
        raise ValidationError("Only the example.test fixture receiver is allowed.")


def fixture_probe_enabled(project):
    # Exercise the dashboard probe capability without enabling Go history or
    # contacting any external receiver. The real creation path still checks it.
    return True


def fixture_check_destination(project, url, *, force=False):
    return {"reachable": url == "https://receiver.example.test/webhook"}


reachability.probe_enabled = fixture_probe_enabled
reachability.check_destination = fixture_check_destination
passwordless._mail = capture_test_code
account_erasure_api._mail = capture_test_code
webhook_serializers.validate_public_webhook_url = test_receiver_only

if __name__ == "__main__":
    from django.core.management import execute_from_command_line

    execute_from_command_line(["manage.py", "runserver", "127.0.0.1:8765", "--noreload"])
