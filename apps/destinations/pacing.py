"""Deployment gate shared by the dashboard and the fleet publisher."""

import os

from apps.webhooks.models import Project


def destination_pacing_available(project):
    # The operator enables this on both services after all delivery workers
    # have been verified to accept the paced envelope.
    return (
        os.environ.get("HOOKSTRIDE_DESTINATION_PACING") == "verified-v1"
        and project.environment == Project.Environment.PRODUCTION
        and project.django_admission_epoch is not None
    )
