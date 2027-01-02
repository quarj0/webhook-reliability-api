"""Read-only admission of the entire immutable production runtime image set.

The legacy API-only controller keeps its existing discovery path until the
Go/Django host transaction is ready. This module is for that permanent
transaction, not an independent deployment entrypoint.
"""

import re

from discover_production_candidate import discover
from production_candidate_admission import GO_IMAGES, IMAGE
from production_receipt_r2 import ReleaseBucket
from verify_production_candidate import verified_candidate, verified_go_candidate


def discover_stack(client, deployed, release_bucket=None):
    """Return one exact CI-bound Django + Go + egress candidate, or a hold.

    Existing discovery verifies the latest successful main push, refuses
    older duplicate runs, and rechecks main and the full run record after
    our paired receipt verification. Both receipts must share that identity.
    """
    def verify_pair(client, run_id):
        bucket = release_bucket or ReleaseBucket.from_env("READ")
        django = verified_candidate(client, run_id, bucket, require_r2=True)
        go = verified_go_candidate(client, run_id, bucket)
        identity = ("revision", "run_id", "run_attempt")
        if any(django.get(field) != go.get(field) for field in identity):
            raise ValueError("Django and Go receipts refer to different CI attempts")
        if set(django) != {*identity, "image"} or set(go) != {*identity, "images"}:
            raise ValueError("Unexpected stack receipt fields")
        images = go["images"]
        if (
            not isinstance(images, dict) or set(images) != set(GO_IMAGES)
            or not isinstance(django["image"], str)
            or not re.fullmatch(IMAGE, django["image"])
            or any(
                not isinstance(images[role], str) or not re.fullmatch(pattern, images[role])
                for role, pattern in GO_IMAGES.items()
            )
        ):
            raise ValueError("Incomplete or invalid immutable runtime image set")
        # Keep the old image field for discovery's existing Django validation.
        # The new host transaction consumes only the complete images mapping.
        return {**django, "images": {"django": django["image"], **images}}

    return discover(client, deployed, verify_pair)
