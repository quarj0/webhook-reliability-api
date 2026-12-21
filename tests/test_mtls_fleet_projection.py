"""Real disposable Django-to-Go scope publication and fail-closed refresh."""

import base64
import hashlib
import json
from datetime import timedelta
from uuid import uuid4

import psycopg
import pytest
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from django.core.management.base import CommandError
from django.utils import timezone
from psycopg import sql

from apps.controlplane.go_delivery_sync import sync_destination_delivery
from apps.controlplane.go_mtls_sync import publish_mtls_snapshot
from apps.controlplane.go_project_sync import (
    read_locked_configuration,
    sync_api_keys,
    sync_destinations,
)
from apps.destinations.management.commands.prepare_mtls_staging_runtime import Command
from apps.destinations.models import (
    EndpointMTLSCredential,
    InboundMTLSCredential,
    ProjectMTLSEntitlement,
)
from apps.destinations.mtls_credentials import (
    encrypt_client_identity,
    receiver_url_digest,
    validate_client_identity,
)
from apps.webhooks.models import Endpoint
from tests.test_destination_mtls_preparation import identity
from tests.test_go_project_sync import go_intake, staging_project  # noqa: F401


@pytest.mark.django_db(transaction=True)
def test_mtls_scoped_fleet_projection_and_revoke(staging_project, go_intake, settings, monkeypatch):  # noqa: F811
    _, dsn = go_intake
    settings.WEBHOOK_INGRESS_ENCRYPTION_KEY = base64.urlsafe_b64encode(b"m" * 32).decode()
    project = staging_project()
    endpoint = Endpoint.objects.create(
        project=project, name="mTLS Standard", url="https://example.com",
        signing_protocol=Endpoint.SigningProtocol.STANDARD_WEBHOOKS,
    )
    normal = Endpoint.objects.create(project=project, name="Ordinary", url="https://example.org")
    now = timezone.now()
    project.django_admission_epoch = uuid4()
    project.save(update_fields=["django_admission_epoch"])
    polling = Endpoint.objects.create(
        project=project, name="Polling", url="", transport=Endpoint.Transport.POLLING,
        auto_replay_epoch=None, auto_replay_preference=False,
    )
    grant = ProjectMTLSEntitlement.objects.create(
        project=project,
        account=project.account,
        environment=project.environment,
        expires_at=now + timedelta(hours=1),
    )
    material = identity()
    meta = validate_client_identity(**material, now=now)
    generation = uuid4()
    cred = EndpointMTLSCredential.objects.create(
        endpoint=endpoint,
        generation=generation,
        certificate_fingerprint=meta.fingerprint,
        receiver_url_digest=receiver_url_digest(endpoint.url),
        valid_from=meta.valid_from,
        valid_until=meta.valid_until,
        credential_ciphertext=encrypt_client_identity(
            endpoint,
            generation,
            **material,
        ),
    )
    external, internal = (hashlib.sha256(uuid4().bytes).hexdigest() for _ in range(2))
    InboundMTLSCredential.objects.create(
        project=project,
        account=project.account,
        environment=project.environment,
        name="Fixture",
        external_digest=external,
        internal_digest=internal,
        masked_key="whmtls_fixture",
        certificate_fingerprint=meta.fingerprint,
        certificate_expires_at=meta.valid_until,
        expires_at=now + timedelta(hours=1),
    )
    key = b"x" * 32

    def snapshot():
        return read_locked_configuration(project.pk, key, None, fleet=True)

    role = f"mtls_fixture_{uuid4().hex[:14]}"
    auth_role = f"mtls_auth_fixture_{uuid4().hex[:14]}"
    with psycopg.connect(dsn, autocommit=True) as target:
        with target.cursor() as cursor:
            cursor.execute(sql.SQL("CREATE ROLE {} NOLOGIN").format(sql.Identifier(role)))
            cursor.execute(sql.SQL("CREATE ROLE {} NOLOGIN").format(sql.Identifier(auth_role)))
            cursor.execute(
                sql.SQL("GRANT USAGE ON SCHEMA hookstride_data TO {}").format(sql.Identifier(role))
            )
            signatures = [
                "publish_mtls_delivery_projection(uuid,uuid,uuid,uuid,bytea,timestamptz,bytea)",
                "tombstone_required_mtls_delivery(uuid,uuid,uuid,uuid)",
                "publish_inbound_mtls_binding(uuid,uuid,bytea,bytea,bytea,uuid,timestamptz)",
                "revoke_missing_inbound_mtls_bindings(uuid,uuid,bytea[])",
            ]
            for signature in signatures:
                cursor.execute(
                    sql.SQL(
                        f"GRANT EXECUTE ON FUNCTION hookstride_data.{signature} TO {{}}"
                    ).format(sql.Identifier(role))
                )
            cursor.execute(
                "INSERT INTO hookstride_data.projects(id,active,config_expires_at) "
                "VALUES(%s,true,now()+interval '5 minutes')",
                (project.pk,),
            )
            cursor.execute(
                "INSERT INTO hookstride_data.workspace_intake_projects(project_id,workspace_id) "
                "VALUES(%s,%s)",
                (project.pk, project.account_id),
            )
            cursor.execute(
                """INSERT INTO hookstride_data.mtls_runtime_authority(
                       project_id,workspace_id,publisher_login,worker_login,listener_login,ingress_writer_login,
                       inbound_enabled,outbound_enabled,expires_at)
                   VALUES(%s,%s,to_regrole(%s)::oid,to_regrole(session_user)::oid,
                          to_regrole(%s)::oid,to_regrole(session_user)::oid,true,true,
                          now()+interval '30 minutes')""",
                (project.pk, project.account_id, role, auth_role),
            )
        try:
            # Actual operator preparation must fail until both Django and
            # Go agree the exact receiver is paused and drained.
            command = Command()
            options = {
                "workspace": project.account_id,
                "project": project.pk,
                "destination": endpoint.pk,
                "inbound": False,
            }
            target.execute(
                "INSERT INTO hookstride_data.destinations(project_id,id,active) VALUES(%s,%s,true)",
                (project.pk, endpoint.pk),
            )
            with pytest.raises(CommandError, match="Pause"):
                command._prepare(target, role, options)
            endpoint.is_active = False
            endpoint.save(update_fields=["is_active"])
            with pytest.raises(CommandError, match="paused and drained"):
                command._prepare(target, role, options)
            target.execute(
                "UPDATE hookstride_data.destinations SET active=false "
                "WHERE project_id=%s AND id=%s",
                (project.pk, endpoint.pk),
            )
            command._prepare(target, role, options)
            command._prepare(target, role, {**options, "destination": None, "inbound": True})
            cred.refresh_from_db()
            grant.refresh_from_db()
            assert cred.required_at and grant.runtime_inbound and grant.runtime_outbound
            assert target.execute(
                "SELECT mtls_required,octet_length(config) FROM "
                "hookstride_data.destination_delivery "
                "WHERE project_id=%s AND destination_id=%s",
                (project.pk, endpoint.pk),
            ).fetchone() == (True, 0)
            assert not Endpoint.objects.get(pk=endpoint.pk).is_active
            endpoint.is_active = True
            endpoint.save(update_fields=["is_active"])
            # Global rollout off: sticky destination is omitted from ordinary signing
            # even when both the project contract and credential are valid.
            monkeypatch.delenv("HOOKSTRIDE_GO_STAGING_MTLS", raising=False)
            disabled = snapshot()
            assert {pk for pk, _ in disabled.delivery} == {normal.pk}
            assert disabled.mtls.required[0].ciphertext == b""
            assert not disabled.mtls.inbound_runtime
            monkeypatch.setenv("HOOKSTRIDE_GO_STAGING_MTLS", "1")
            prepared = snapshot()
            assert {pk for pk, _ in prepared.delivery} == {normal.pk}
            assert prepared.mtls.required[0].ciphertext
            assert prepared.polling_destinations == ((polling.pk, "Polling"),)
            assert all(item.destination != polling.pk for item in prepared.mtls.required)
            v4 = prepared.mtls.required[0].ciphertext
            aad = f"hookstride:go-destination:v4:{project.pk}:{endpoint.pk}".encode()
            wrapped = json.loads(AESGCM(key).decrypt(v4[:12], v4[12:], aad))
            inner = base64.b64decode(wrapped["delivery"], validate=True)
            aad = f"hookstride:go-destination:v3:{project.pk}:{endpoint.pk}".encode()
            standard = json.loads(AESGCM(key).decrypt(inner[:12], inner[12:], aad))
            assert standard["signing_protocol"] == "standard_webhooks"
            assert standard["secret"] == endpoint.signing_secret
            assert len(prepared.mtls.inbound) == 1

            def publish(config):
                with target.transaction(), target.cursor() as cursor:
                    sync_api_keys(cursor, project.pk, config.keys, key_scopes=config.key_scopes)
                    sync_destinations(cursor, project.pk, config.destinations)
                    sync_destination_delivery(
                        cursor,
                        project.pk,
                        config.delivery,
                        config.delivery_replay_policies,
                        preserve_required=tuple(item.destination for item in config.mtls.required),
                    )
                    publish_mtls_snapshot(cursor, config.mtls, publisher_login=role)

            publish(prepared)
            delivery = target.execute(
                "SELECT mtls_required,octet_length(config) FROM "
                "hookstride_data.destination_delivery "
                "WHERE project_id=%s AND destination_id=%s",
                (project.pk, endpoint.pk),
            ).fetchone()
            assert delivery[0] and delivery[1] > 0
            assert target.execute(
                "SELECT scopes FROM hookstride_data.api_keys WHERE digest=%s",
                (bytes.fromhex(internal),),
            ).fetchone() == (["events:write"],)
            # Revocation never falls back to ordinary signed delivery.
            cred.revoked_at = timezone.now()
            cred.credential_ciphertext = ""
            cred.save(update_fields=["revoked_at", "credential_ciphertext"])
            grant.revoked_at = timezone.now()
            grant.save(update_fields=["revoked_at"])
            revoked = snapshot()
            assert {pk for pk, _ in revoked.delivery} == {normal.pk}
            assert revoked.mtls.required[0].ciphertext == b""
            assert revoked.mtls.inbound_runtime and not revoked.mtls.inbound
            publish(revoked)
            assert target.execute(
                "SELECT mtls_required,octet_length(config) FROM "
                "hookstride_data.destination_delivery "
                "WHERE project_id=%s AND destination_id=%s",
                (project.pk, endpoint.pk),
            ).fetchone() == (True, 0)
            assert target.execute(
                "SELECT revoked_at IS NOT NULL FROM hookstride_data.api_keys WHERE digest=%s",
                (bytes.fromhex(internal),),
            ).fetchone() == (True,)
            assert target.execute(
                "SELECT mtls_required,octet_length(config)>0 FROM "
                "hookstride_data.destination_delivery "
                "WHERE project_id=%s AND destination_id=%s",
                (project.pk, normal.pk),
            ).fetchone() == (False, True)
        finally:
            target.execute(
                "DELETE FROM hookstride_data.mtls_runtime_authority WHERE project_id=%s",
                (project.pk,),
            )
            target.execute(sql.SQL("DROP OWNED BY {}").format(sql.Identifier(role)))
            target.execute(sql.SQL("DROP ROLE {}").format(sql.Identifier(role)))
            target.execute(sql.SQL("DROP ROLE {}").format(sql.Identifier(auth_role)))
