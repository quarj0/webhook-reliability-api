"""Separate project/workspace/handoff-bound private manual replay credential."""

import base64
import re
from hashlib import sha256
from hmac import new as hmac_new
from uuid import UUID

from django.conf import settings


def replay_credential(project_id, workspace_id, handoff_epoch, secret=None):
    if secret is None:
        secret = settings.GO_DASHBOARD_REPLAY_TOKEN
        if not secret:
            # API and config-sync share the protected source encryption root.
            # Derive a distinct replay key, never a read or Studio credential.
            root = base64.b64decode(
                settings.WEBHOOK_INGRESS_ENCRYPTION_KEY, altchars=b"-_", validate=True
            )
            if len(root) != 32:
                raise ValueError("Replay key material is unavailable.")
            secret = (
                "whrr_" + hmac_new(root, b"hookstride:dashboard:replay:root:v1", sha256).hexdigest()
            )
    if not isinstance(secret, str) or not re.fullmatch(r"whrr_[0-9a-f]{64}", secret):
        raise ValueError("A separate private dashboard replay secret is required.")
    scope = tuple(str(UUID(str(value))) for value in (project_id, workspace_id, handoff_epoch))
    token = (
        "whrr_"
        + hmac_new(
            bytes.fromhex(secret[5:]),
            ("hookstride:replay:v1:" + ":".join(scope)).encode("ascii"),
            sha256,
        ).hexdigest()
    )
    digest = sha256("\0".join((token, *scope)).encode("ascii")).digest()
    return token, digest


def publish_dashboard_replay_key(cursor, project_id, workspace_id, handoff_epoch, *, bulk_allowed):
    # Deployment order matters: newer sync against an older Go schema must
    # not break existing delivery configuration or advertise replay.
    cursor.execute("SELECT to_regclass('hookstride_data.dashboard_replay_keys')")
    if cursor.fetchone()[0] is None:
        return
    try:
        _, digest = replay_credential(project_id, workspace_id, handoff_epoch)
    except ValueError:
        cursor.execute(
            "DELETE FROM hookstride_data.dashboard_replay_keys WHERE project_id=%s",
            (project_id,),
        )
        return
    # The enclosing commissioning transaction already locks the project and
    # verifies the current allocation/source plan, ownership and handoff.
    cursor.execute(
        """INSERT INTO hookstride_data.dashboard_replay_keys
           (project_id,workspace_id,handoff_epoch,generation,digest,bulk_allowed,expires_at)
           SELECT p.id,b.workspace_id,p.delivery_authority_handoff_epoch,p.config_generation,
                  %s,%s,p.config_expires_at
           FROM hookstride_data.projects p
           JOIN hookstride_data.workspace_intake_projects b ON b.project_id=p.id
           WHERE p.id=%s AND b.workspace_id=%s AND p.delivery_authority_handoff_epoch=%s
             AND p.active AND p.environment='production'
             AND p.config_expires_at > statement_timestamp()
           ON CONFLICT(project_id) DO UPDATE SET
               workspace_id=EXCLUDED.workspace_id,handoff_epoch=EXCLUDED.handoff_epoch,
               generation=EXCLUDED.generation,digest=EXCLUDED.digest,
               bulk_allowed=EXCLUDED.bulk_allowed,expires_at=EXCLUDED.expires_at""",
        (digest, bulk_allowed, project_id, workspace_id, handoff_epoch),
    )
    if cursor.rowcount != 1:
        # Do not leave a stale grant, even if publication authority changed.
        cursor.execute(
            "DELETE FROM hookstride_data.dashboard_replay_keys WHERE project_id=%s",
            (project_id,),
        )
