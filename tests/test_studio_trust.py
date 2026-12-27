from hashlib import sha256
from unittest.mock import MagicMock
from uuid import uuid4

import pytest
from django.apps import apps
from django.core.management import call_command

from apps.controlplane.management.commands.commission_go_fleet import sync_studio_verifier
from apps.destinations.models import StudioVerifier
from apps.destinations.studio_trust import publish_studio_verifier, studio_signer


@pytest.mark.django_db(transaction=True)
def test_migration_and_fleet_sync_publish_only_the_current_public_key(settings):
    settings.SECRET_KEY = "test-only-migration-root-" * 3
    call_command("migrate", interactive=False, verbosity=0)
    kid, signer = studio_signer()
    public = signer.public_key().public_bytes_raw()
    assert kid == sha256(public).hexdigest()[:32]
    assert bytes(StudioVerifier.objects.get(pk=1).public_key) == public

    target = MagicMock()
    cursor = target.cursor.return_value.__enter__.return_value
    cursor.fetchone.return_value = ("studio_verifier",)
    identity = uuid4()
    sync_studio_verifier(target, identity)
    assert cursor.execute.call_args.args[1] == (public, identity)

    settings.SECRET_KEY = "test-only-rotated-root-" * 3
    publish_studio_verifier(None, "default", apps=apps)
    assert bytes(StudioVerifier.objects.get(pk=1).public_key) != public
    settings.SECRET_KEY = "weak"
    publish_studio_verifier(None, "default", apps=apps)
    assert not StudioVerifier.objects.exists()
