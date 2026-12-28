"""Studio service identity. Only the public verifier crosses the control plane."""

from hashlib import sha256

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from django.conf import settings
from django.db import connections


def studio_signer():
    root = settings.SECRET_KEY.encode()
    if len(root) < 50:
        raise ValueError("A strong Django deployment secret is required.")
    seed = HKDF(
        algorithm=hashes.SHA256(), length=32, salt=None,
        info=b"hookstride:dashboard-studio:ed25519:v1",
    ).derive(root)
    key = Ed25519PrivateKey.from_private_bytes(seed)
    return sha256(key.public_key().public_bytes_raw()).hexdigest()[:32], key


def publish_studio_verifier(sender, using, apps=None, **kwargs):
    # The migrate service shares Django's secret. The sync service does not.
    try:
        model = (apps or sender.apps).get_model("destinations", "StudioVerifier")
    except LookupError:  # Rolling back to an earlier migration.
        return
    try:
        _, signer = studio_signer()
    except ValueError:
        model.objects.using(using).filter(pk=1).delete()
        publish_versioned_control_verifier(sender, using, apps=apps)
        return
    model.objects.using(using).update_or_create(
        pk=1, defaults={"public_key": signer.public_key().public_bytes_raw()},
    )
    publish_versioned_control_verifier(sender, using, apps=apps)


def versioned_control_signer():
    """Distinct from legacy Studio, replay credentials and all public API keys."""
    root = settings.SECRET_KEY.encode()
    if len(root) < 50:
        raise ValueError("Strong deployment secret required.")
    seed = HKDF(
        algorithm=hashes.SHA256(), length=32, salt=None,
        info=b"hookstride:versioned-control:ed25519:v1",
    ).derive(root)
    key = Ed25519PrivateKey.from_private_bytes(seed)
    return sha256(key.public_key().public_bytes_raw()).hexdigest(), key



def publish_versioned_control_verifier(sender, using, apps=None):
    try:
        model = (apps or sender.apps).get_model("destinations", "VersionedControlVerifier")
    except LookupError:
        return
    # MigrationExecutor's historical test schema may intentionally lack
    # this later table even when the live app registry knows its model.
    # No verifier means the new private authority remains unavailable.
    if model._meta.db_table not in connections[using].introspection.table_names():
        return
    try:
        _, key = versioned_control_signer()
    except ValueError:
        model.objects.using(using).filter(pk=1).delete()
        return
    model.objects.using(using).update_or_create(
        pk=1, defaults={"public_key": key.public_key().public_bytes_raw()},
    )
