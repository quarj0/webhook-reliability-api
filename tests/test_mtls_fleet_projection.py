"""Real disposable Django-to-Go scope publication and fail-closed refresh."""

import base64
import hashlib
import json
import os
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from queue import Queue
from types import SimpleNamespace
from uuid import uuid4

import psycopg
import pytest
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from django.core.management.base import CommandError
from django.db import DatabaseError, IntegrityError, connection, connections, transaction
from django.utils import timezone
from psycopg import sql
from psycopg.conninfo import make_conninfo

from apps.controlplane.go_delivery_sync import sync_destination_delivery
from apps.controlplane.go_mtls_sync import commission_mtls_scope, publish_mtls_snapshot
from apps.controlplane.go_project_sync import (
    read_locked_configuration,
    sync_api_keys,
    sync_destinations,
)
from apps.controlplane.mtls_fleet_profile import verify_mtls_fleet_profile
from apps.destinations.management.commands.prepare_mtls_staging_runtime import Command
from apps.destinations.management.commands.verify_mtls_staging_projection import checked_projection
from apps.destinations.models import (
    EndpointMTLSCredential,
    InboundMTLSCredential,
    ProjectMTLSEntitlement,
)
from apps.destinations.mtls_activation import (
    _reconcile_verified_workspace,
    reconcile_workspace_mtls_requests,
)
from apps.destinations.mtls_credentials import (
    encrypt_client_identity,
    receiver_url_digest,
    validate_client_identity,
)
from apps.webhooks.models import Endpoint
from tests.enterprise_fixtures import enterprise_contract
from tests.test_destination_mtls_preparation import identity
from tests.test_go_project_sync import go_intake, staging_project  # noqa: F401


@pytest.fixture
def mtls_go_target(go_intake, request):  # noqa: F811
    # The common Go fixture intentionally starts without gated owner DDL.
    # Isolate the genuine delivery-authority install to its own database.
    _, root_dsn = go_intake
    db = getattr(request, "param", None) or "hookstride_mtls_scope_" + uuid4().hex[:16]
    with psycopg.connect(root_dsn, autocommit=True) as admin:
        admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(db)))
        try:
            dsn = make_conninfo(root_dsn, dbname=db)
            subprocess.run(
                [os.environ["HOOKSTRIDE_DATA_PLANE_TEST_BINARY"], "init-schema"],
                check=True,
                timeout=15,
                env={**os.environ, "HOOKSTRIDE_DATA_PLANE_DATABASE_URL": dsn},
            )
            with psycopg.connect(dsn, autocommit=True) as target:
                for name in (
                    "paid_pending_publisher_draft.sql",
                    "delivery_claim_authority_draft.sql",
                ):
                    target.execute(Path("dataplane", name).read_text())
                yield target
        finally:
            admin.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(db)))


@pytest.mark.django_db(transaction=True)
def test_mtls_scoped_fleet_projection_and_revoke(
    staging_project,  # noqa: F811
    mtls_go_target,
    settings,
    monkeypatch,
):  # noqa: F811
    settings.WEBHOOK_INGRESS_ENCRYPTION_KEY = base64.urlsafe_b64encode(b"m" * 32).decode()
    project = staging_project()
    endpoint = Endpoint.objects.create(
        project=project,
        name="mTLS Standard",
        url="https://example.com",
        signing_protocol=Endpoint.SigningProtocol.STANDARD_WEBHOOKS,
    )
    normal = Endpoint.objects.create(project=project, name="Ordinary", url="https://example.org")
    now = timezone.now()
    project.django_admission_epoch = uuid4()
    project.save(update_fields=["django_admission_epoch"])
    polling = Endpoint.objects.create(
        project=project,
        name="Polling",
        url="",
        transport=Endpoint.Transport.POLLING,
        auto_replay_epoch=None,
        auto_replay_preference=False,
    )
    contract = enterprise_contract(project.account, expires_at=now + timedelta(hours=1))
    material = identity()
    meta = validate_client_identity(**material, now=now)
    generation = uuid4()
    cred = EndpointMTLSCredential.objects.create(
        endpoint=endpoint,
        enterprise_contract=contract,
        generation=generation,
        certificate_fingerprint=meta.fingerprint,
        receiver_url_digest=receiver_url_digest(endpoint.url),
        valid_from=meta.valid_from,
        valid_until=meta.valid_until,
        credential_ciphertext=encrypt_client_identity(
            endpoint,
            generation,
            enterprise_contract_id=contract.pk,
            **material,
        ),
    )
    external, internal = (hashlib.sha256(uuid4().bytes).hexdigest() for _ in range(2))
    InboundMTLSCredential.objects.create(
        project=project,
        account=project.account,
        environment=project.environment,
        name="Fixture",
        enterprise_contract=contract,
        external_digest=external,
        internal_digest=internal,
        masked_key="whmtls_fixture",
        certificate_fingerprint=meta.fingerprint,
        certificate_expires_at=meta.valid_until,
        expires_at=now + timedelta(hours=1),
    )
    key = b"x" * 32

    def legacy_fixture_profile():
        # This older scope test deliberately uses NOLOGIN SQL fixture roles.
        # The separate production test below uses verified actual logins.
        return (
            SimpleNamespace(inbound=True) if os.environ.get("HOOKSTRIDE_GO_STAGING_MTLS") == "1"
            else None
        )

    def snapshot():
        return read_locked_configuration(
            project.pk, key, None, fleet=True, mtls_runtime_profile=legacy_fixture_profile(),
        )

    role = f"mtls_fixture_{uuid4().hex[:14]}"
    auth_role = f"mtls_auth_fixture_{uuid4().hex[:14]}"
    worker_role = f"mtls_worker_fixture_{uuid4().hex[:14]}"
    monkeypatch.setenv("HOOKSTRIDE_GO_STAGING_MTLS", "1")
    target = mtls_go_target
    with target.cursor() as cursor:
        cursor.execute(sql.SQL("CREATE ROLE {} NOLOGIN").format(sql.Identifier(role)))
        cursor.execute(sql.SQL("CREATE ROLE {} NOLOGIN").format(sql.Identifier(auth_role)))
        cursor.execute(sql.SQL("CREATE ROLE {} NOLOGIN").format(sql.Identifier(worker_role)))
        for name, signature in (
            (worker_role, "verify_mtls_delivery_claim(uuid,uuid,uuid,uuid,uuid,uuid,bytea)"),
            (auth_role, "record_mtls_listener_presence(text,text,timestamptz)"),
            (
                worker_role,
                "lookup_inbound_mtls_binding(bytea,bytea,boolean,bytea,uuid,uuid,text,uuid)",
            ),
            (
                auth_role,
                "lookup_inbound_mtls_binding(bytea,bytea,boolean,bytea,uuid,uuid,text,uuid)",
            ),
        ):
            cursor.execute(
                sql.SQL("GRANT USAGE ON SCHEMA hookstride_data TO {}").format(sql.Identifier(name))
            )
            cursor.execute(
                sql.SQL(f"GRANT EXECUTE ON FUNCTION hookstride_data.{signature} TO {{}}").format(
                    sql.Identifier(name)
                )
            )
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
                sql.SQL(f"GRANT EXECUTE ON FUNCTION hookstride_data.{signature} TO {{}}").format(
                    sql.Identifier(role)
                )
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
            "UPDATE hookstride_data.projects SET delivery_authority_login=to_regrole(%s)::oid "
            "WHERE id=%s",
            (worker_role, project.pk),
        )

        def auto_scope(config):
            return commission_mtls_scope(
                cursor,
                config,
                publisher_login=role,
                worker_login=worker_role,
                allocation_expires_at=now + timedelta(hours=1),
                listener_login=auth_role,
                writer_login=worker_role,
            )

        scoped = auto_scope(snapshot().mtls)
        assert scoped and scoped.inbound and scoped.contract_expires_at == contract.valid_until
        assert cursor.execute(
            "SELECT inbound_enabled,outbound_enabled FROM hookstride_data.mtls_runtime_authority "
            "WHERE project_id=%s",
            (project.pk,),
        ).fetchone() == (True, True)
        # A second actual Enterprise workspace receives the same runtime
        # authority, without an operator-issued workspace/project whitelist.
        other = staging_project()
        enterprise_contract(other.account)
        other.django_admission_epoch = uuid4()
        other.save(update_fields=["django_admission_epoch"])
        cursor.execute(
            "INSERT INTO hookstride_data.projects(id,active,config_expires_at,"
            "delivery_authority_login) "
            "VALUES(%s,true,now()+interval '5 minutes',to_regrole(%s)::oid)",
            (other.pk, worker_role),
        )
        cursor.execute(
            "INSERT INTO hookstride_data.workspace_intake_projects(project_id,workspace_id) "
            "VALUES(%s,%s)",
            (other.pk, other.account_id),
        )
        other_snapshot = read_locked_configuration(
            other.pk, key, None, fleet=True, mtls_runtime_profile=legacy_fixture_profile(),
        ).mtls
        assert auto_scope(other_snapshot)
        assert auto_scope(replace(other_snapshot, workspace=project.account_id)) is None
        assert cursor.execute(
            "SELECT workspace_id FROM hookstride_data.mtls_runtime_authority WHERE project_id=%s",
            (other.pk,),
        ).fetchone() == (other.account_id,)
        with pytest.raises(psycopg.errors.InsufficientPrivilege), target.transaction():
            cursor.execute(sql.SQL("SET LOCAL ROLE {}").format(sql.Identifier(role)))
            cursor.execute(
                "UPDATE hookstride_data.mtls_runtime_authority SET expires_at=now() "
                "WHERE project_id=%s",
                (project.pk,),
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
            "UPDATE hookstride_data.destinations SET active=false WHERE project_id=%s AND id=%s",
            (project.pk, endpoint.pk),
        )
        # A customer request is durable while Go is paused but not yet
        # drained. A stale snapshot must never acknowledge another generation.
        if connection.vendor == "postgresql":
            # The real UPDATE starts while POST's endpoint row lock is held.
            # Its trigger must see the newly committed request even though
            # the statement began before that request was visible.
            started = Queue()
            def racing_resume():
                try:
                    with transaction.atomic(), connection.cursor() as cursor:
                        cursor.execute("SET LOCAL lock_timeout = '4s'")
                        cursor.execute("SELECT pg_backend_pid()")
                        started.put(cursor.fetchone()[0])
                        cursor.execute(
                            "UPDATE webhooks_endpoint SET is_active=true WHERE id=%s",
                            (endpoint.pk,),
                        )
                except IntegrityError:
                    return False
                finally:
                    connections.close_all()
                return True

            with ThreadPoolExecutor(max_workers=1) as executor:
                with transaction.atomic():
                    Endpoint.objects.select_for_update().get(pk=endpoint.pk)
                    cred.activation_requested_at = timezone.now()
                    cred.save(update_fields=["activation_requested_at"])
                    resume = executor.submit(racing_resume)
                    pid = started.get(timeout=3)
                    deadline = time.monotonic() + 2
                    blocked = False
                    while time.monotonic() < deadline:
                        with connection.cursor() as cursor:
                            cursor.execute("SELECT pg_stat_clear_snapshot()")
                            cursor.execute(
                                "SELECT wait_event_type FROM pg_stat_activity WHERE pid=%s", (pid,),
                            )
                            row = cursor.fetchone()
                        if row == ("Lock",):
                            blocked = True
                            break
                        time.sleep(0.02)
                    assert blocked
                assert resume.result(timeout=5) is False
            assert not Endpoint.objects.get(pk=endpoint.pk).is_active
        else:
            cred.activation_requested_at = timezone.now()
            cred.save(update_fields=["activation_requested_at"])
        with pytest.raises(CommandError, match="pending credential request changed"):
            command._prepare(target, role, {**options, "requested_generation": uuid4()})
        if connection.vendor == "postgresql":
            with pytest.raises(IntegrityError), transaction.atomic():
                Endpoint.objects.filter(pk=endpoint.pk).update(is_active=True)
            with pytest.raises(IntegrityError), transaction.atomic():
                Endpoint.objects.filter(pk=endpoint.pk).update(url="https://other.example.org")
            # Legacy direct SQL has no alternate scope or transport escape.
            with pytest.raises(DatabaseError), transaction.atomic(), connection.cursor() as cursor:
                cursor.execute(
                    "UPDATE webhooks_endpoint SET project_id=%s WHERE id=%s",
                    (other.pk, endpoint.pk),
                )
            with pytest.raises(DatabaseError), transaction.atomic(), connection.cursor() as cursor:
                cursor.execute(
                    "UPDATE webhooks_endpoint SET transport='polling' WHERE id=%s", (endpoint.pk,),
                )
        _reconcile_verified_workspace(target, project.account_id, role)
        command._prepare(target, role, {**options, "destination": None, "inbound": True})
        cred.refresh_from_db()
        grant = ProjectMTLSEntitlement.objects.get(project=project)
        assert cred.required_at and grant.runtime_inbound and grant.runtime_outbound
        assert grant.outbound_verified_until > timezone.now()
        assert cred.activation_last_attempt_at is not None
        if connection.vendor == "postgresql":
            with pytest.raises(DatabaseError), transaction.atomic(), connection.cursor() as cursor:
                cursor.execute(
                    "UPDATE webhooks_endpoint SET project_id=%s WHERE id=%s",
                    (other.pk, endpoint.pk),
                )
            with pytest.raises(DatabaseError), transaction.atomic(), connection.cursor() as cursor:
                cursor.execute(
                    "UPDATE webhooks_endpoint SET transport='polling' WHERE id=%s", (endpoint.pk,),
                )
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

        def publish(config, *, allocation_expiry=now + timedelta(hours=1), listener=auth_role):
            with target.transaction(), target.cursor() as cursor:
                cursor.execute(
                    "UPDATE hookstride_data.projects SET "
                    "config_expires_at=now()+interval '5 minutes' WHERE id=%s",
                    (project.pk,),
                )
                sync_api_keys(cursor, project.pk, config.keys, key_scopes=config.key_scopes)
                sync_destinations(cursor, project.pk, config.destinations)
                sync_destination_delivery(
                    cursor,
                    project.pk,
                    config.delivery,
                    config.delivery_replay_policies,
                    preserve_required=tuple(item.destination for item in config.mtls.required),
                )
                commissioned = commission_mtls_scope(
                    cursor,
                    config.mtls,
                    publisher_login=role,
                    worker_login=worker_role,
                    allocation_expires_at=allocation_expiry,
                    listener_login=listener,
                    writer_login=worker_role,
                )
                assert commissioned
                publish_mtls_snapshot(cursor, commissioned, publisher_login=role)

        publish(prepared)
        projection = {
            "workspace": project.account_id,
            "project": project.pk,
            "destination": endpoint.pk,
            "generation": generation,
        }
        assert checked_projection(target, **projection)
        _reconcile_verified_workspace(target, project.account_id, role)
        cred.refresh_from_db()
        runtime = ProjectMTLSEntitlement.objects.get(project=project)
        assert runtime.verified_contract_id == contract.pk
        assert runtime.verified_handoff_epoch == project.django_admission_epoch
        assert runtime.inbound_verified_until > timezone.now()
        assert runtime.listener_verified_until is None
        assert not target.execute(
            "SELECT has_function_privilege(%s,"
            "'hookstride_data.record_mtls_listener_presence(text,text,timestamptz)','EXECUTE')",
            (worker_role,),
        ).fetchone()[0]
        # Use a real PostgreSQL session identity, not the source owner role.
        with target.transaction(), target.cursor() as pulse:
            pulse.execute(sql.SQL("SET LOCAL SESSION AUTHORIZATION {}").format(
                sql.Identifier(auth_role),
            ))
            args = (worker_role, "mtls-dev.example.com", timezone.now() + timedelta(hours=1))
            assert pulse.execute(
                "SELECT hookstride_data.record_mtls_listener_presence(%s,%s,%s)",
                (role, args[1], args[2]),
            ).fetchone() == (False,)
            assert pulse.execute(
                "SELECT hookstride_data.record_mtls_listener_presence(%s,%s,%s)",
                (worker_role, "unsigned.example.com", args[2]),
            ).fetchone() == (False,)
            assert pulse.execute(
                "SELECT hookstride_data.record_mtls_listener_presence(%s,%s,%s)", args,
            ).fetchone() == (True,)
        _reconcile_verified_workspace(target, project.account_id, role)
        runtime.refresh_from_db()
        assert runtime.listener_hostname == "mtls-dev.example.com"
        assert timezone.now() < runtime.listener_verified_until <= runtime.inbound_verified_until
        assert cred.projection_verified_generation == generation
        assert timezone.now() < cred.projection_verified_until <= runtime.outbound_verified_until
        assert not checked_projection(target, **{**projection, "workspace": other.account_id})
        assert not checked_projection(target, **{**projection, "project": other.pk})
        assert not checked_projection(target, **{**projection, "destination": normal.pk})
        assert not checked_projection(target, **{**projection, "generation": uuid4()})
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
        # Final minute of an allocation: bounded authority expiry must shorten
        # the same live token/config, not permanently revoke it at rollover.
        rollover = timezone.now() + timedelta(seconds=45)
        short = read_locked_configuration(
            project.pk,
            key,
            None,
            fleet=True,
            mtls_authority_deadline=rollover,
            mtls_runtime_profile=legacy_fixture_profile(),
        )
        assert short.mtls.required[0].ciphertext and short.mtls.required[0].expires_at <= rollover
        publish(short, allocation_expiry=rollover)
        binding = target.execute(
            "SELECT expires_at,revoked_at FROM hookstride_data.inbound_mtls_keys "
            "WHERE external_digest=%s",
            (bytes.fromhex(external),),
        ).fetchone()
        assert binding[0] <= rollover and binding[1] is None
        assert target.execute(
            "SELECT octet_length(config)>0 FROM hookstride_data.destination_delivery "
            "WHERE project_id=%s AND destination_id=%s",
            (project.pk, endpoint.pk),
        ).fetchone() == (True,)
        publish(snapshot())
        assert target.execute(
            "SELECT expires_at>%s,revoked_at IS NULL FROM hookstride_data.inbound_mtls_keys "
            "WHERE external_digest=%s",
            (rollover, bytes.fromhex(external)),
        ).fetchone() == (True, True)
        # A missing globally configured listener role suspends acceptance, but
        # once readiness returns the still-authorized token is restored.
        publish(snapshot(), listener=None)
        _reconcile_verified_workspace(target, project.account_id, role)
        runtime.refresh_from_db()
        assert runtime.inbound_verified_until is None
        assert runtime.listener_verified_until is None
        assert runtime.outbound_verified_until > timezone.now()
        assert target.execute(
            "SELECT inbound_enabled FROM hookstride_data.mtls_runtime_authority "
            "WHERE project_id=%s",
            (project.pk,),
        ).fetchone() == (False,)
        assert target.execute(
            "SELECT revoked_at IS NULL FROM hookstride_data.inbound_mtls_keys "
            "WHERE external_digest=%s",
            (bytes.fromhex(external),),
        ).fetchone() == (True,)
        publish(snapshot())
        assert target.execute(
            "SELECT revoked_at IS NULL FROM hookstride_data.api_keys WHERE digest=%s",
            (bytes.fromhex(internal),),
        ).fetchone() == (True,)
        # Revocation never falls back to ordinary signed delivery.
        cred.revoked_at = timezone.now()
        cred.credential_ciphertext = ""
        cred.save(update_fields=["revoked_at", "credential_ciphertext"])
        contract.status = contract.Status.REVOKED
        contract.save(update_fields=["status"])
        revoked = snapshot()
        assert {pk for pk, _ in revoked.delivery} == {normal.pk}
        assert revoked.mtls.required[0].ciphertext == b""
        assert revoked.mtls.inbound_runtime and not revoked.mtls.inbound
        publish(revoked)
        assert not checked_projection(target, **projection)
        _reconcile_verified_workspace(target, project.account_id, role)
        cred.refresh_from_db()
        runtime.refresh_from_db()
        assert cred.projection_verified_generation is None
        assert cred.projection_verified_until is None
        assert runtime.inbound_verified_until is None and runtime.outbound_verified_until is None
        assert target.execute(
            "SELECT inbound_enabled,outbound_enabled,expires_at<=now() "
            "FROM hookstride_data.mtls_runtime_authority WHERE project_id=%s",
            (project.pk,),
        ).fetchone() == (False, False, True)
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
            "DELETE FROM hookstride_data.mtls_runtime_authority WHERE project_id=ANY(%s::uuid[])",
            ([project.pk, other.pk],),
        )
        target.execute(sql.SQL("DROP OWNED BY {}").format(sql.Identifier(role)))
        target.execute(sql.SQL("DROP ROLE {}").format(sql.Identifier(role)))
        target.execute(sql.SQL("DROP OWNED BY {}").format(sql.Identifier(auth_role)))
        target.execute(sql.SQL("DROP ROLE {}").format(sql.Identifier(auth_role)))
        target.execute(sql.SQL("DROP OWNED BY {}").format(sql.Identifier(worker_role)))
        target.execute(sql.SQL("DROP ROLE {}").format(sql.Identifier(worker_role)))


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("mtls_go_target", ["hookstride"], indirect=True)
def test_production_mtls_profile_and_scoped_self_service(
    staging_project,  # noqa: F811
    mtls_go_target, monkeypatch, settings,
):
    target = mtls_go_target
    assert target.info.dbname == "hookstride" and target.info.host == "127.0.0.1"
    settings.WEBHOOK_INGRESS_ENCRYPTION_KEY = base64.urlsafe_b64encode(b"m" * 32).decode()
    suffix = uuid4().hex[:9]
    publisher, worker, listener, writer = [f"mtls_{name}_{suffix}" for name in "pwhi"]
    roles = (publisher, worker, listener, writer)
    password = "mtls-disposable-fixture-only"
    scope = (
        "publish_mtls_delivery_projection(uuid,uuid,uuid,uuid,bytea,timestamptz,bytea)",
        "tombstone_required_mtls_delivery(uuid,uuid,uuid,uuid)",
        "publish_inbound_mtls_binding(uuid,uuid,bytea,bytea,bytea,uuid,timestamptz)",
        "revoke_missing_inbound_mtls_bindings(uuid,uuid,bytea[])",
    )
    proof = "lookup_inbound_mtls_binding(bytea,bytea,boolean,bytea,uuid,uuid,text,uuid)"
    ready = "mtls_service_target_ready(uuid)"

    def grant(login, functions):
        for fn in functions:
            target.execute(sql.SQL(
                f"GRANT EXECUTE ON FUNCTION hookstride_data.{fn} TO {{}}",
            ).format(sql.Identifier(login)))

    try:
        for role in roles:
            target.execute(sql.SQL("CREATE ROLE {} LOGIN PASSWORD {}").format(
                sql.Identifier(role), sql.Literal(password),
            ))
            target.execute(sql.SQL("GRANT USAGE ON SCHEMA hookstride_data TO {}").format(
                sql.Identifier(role),
            ))
        grant(publisher, scope)
        grant(worker, ("verify_mtls_delivery_claim(uuid,uuid,uuid,uuid,uuid,uuid,bytea)",))
        grant(listener, (proof, ready, "record_mtls_listener_presence(text,text,timestamptz)"))
        grant(writer, (proof, ready))
        target_id, = target.execute(
            "SELECT id FROM hookstride_data.workspace_escrow_authority WHERE singleton",
        ).fetchone()
        monkeypatch.setenv("HOOKSTRIDE_GO_FLEET_TARGET_ID", str(target_id))
        monkeypatch.setenv("HOOKSTRIDE_GO_MTLS_PUBLISHER_LOGIN", publisher)
        monkeypatch.setenv("HOOKSTRIDE_GO_MTLS_LISTENER_LOGIN", listener)
        monkeypatch.setenv("HOOKSTRIDE_GO_MTLS_INGRESS_WRITER_LOGIN", writer)
        monkeypatch.delenv("HOOKSTRIDE_GO_STAGING_MTLS", raising=False)

        def verify(*, pin=target_id, login=worker):
            return verify_mtls_fleet_profile(target, expected_target_id=pin, worker_login=login)

        profile = verify()
        assert profile and profile.inbound and profile.listener_hostname == "mtls.hookstride.com"
        assert verify(pin=uuid4()) is None
        assert verify(login=writer) is None
        monkeypatch.setenv("HOOKSTRIDE_GO_MTLS_INGRESS_WRITER_LOGIN", worker)
        invalid_pair = verify()
        assert invalid_pair and not invalid_pair.inbound
        monkeypatch.setenv("HOOKSTRIDE_GO_MTLS_INGRESS_WRITER_LOGIN", writer)
        target.execute(sql.SQL("GRANT SELECT(id) ON hookstride_data.projects TO {}").format(
            sql.Identifier(listener),
        ))
        overgranted = verify()
        assert overgranted and not overgranted.inbound
        target.execute(sql.SQL("REVOKE SELECT(id) ON hookstride_data.projects FROM {}").format(
            sql.Identifier(listener),
        ))
        target.execute(
            "ALTER TABLE hookstride_data.mtls_runtime_authority RENAME TO old_mtls_fixture",
        )
        try:
            assert verify() is None
        finally:
            target.execute(
                "ALTER TABLE hookstride_data.old_mtls_fixture RENAME TO mtls_runtime_authority",
            )

        project = staging_project()
        now = timezone.now()
        project.django_admission_epoch = uuid4()
        project.save(update_fields=["django_admission_epoch"])
        endpoint = Endpoint.objects.create(
            project=project, name="Production MTLS",
            url="https://example.com/mtls", is_active=False,
        )
        contract = enterprise_contract(project.account, expires_at=now + timedelta(hours=1))
        material = identity()
        meta = validate_client_identity(**material, now=now)
        generation = uuid4()
        credential = EndpointMTLSCredential.objects.create(
            endpoint=endpoint, enterprise_contract=contract, generation=generation,
            certificate_fingerprint=meta.fingerprint,
            receiver_url_digest=receiver_url_digest(endpoint.url),
            valid_from=meta.valid_from, valid_until=meta.valid_until, activation_requested_at=now,
            credential_ciphertext=encrypt_client_identity(
                endpoint, generation, enterprise_contract_id=contract.pk, **material,
            ),
        )
        target.execute(
            "INSERT INTO hookstride_data.projects"
            "(id,active,config_expires_at,delivery_authority_login)"
            " VALUES(%s,true,now()+interval '5 minutes',to_regrole(%s)::oid)",
            (project.pk, worker),
        )
        target.execute(
            "INSERT INTO hookstride_data.workspace_intake_projects"
            "(project_id,workspace_id) VALUES(%s,%s)",
            (project.pk, project.account_id),
        )
        target.execute(
            "INSERT INTO hookstride_data.destinations(id,project_id,active) VALUES(%s,%s,false)",
            (endpoint.pk, project.pk),
        )
        config = read_locked_configuration(
            project.pk, b"x" * 32, None, fleet=True, mtls_runtime_profile=profile,
        )
        assert config.mtls.contract_expires_at == contract.valid_until
        assert config.mtls.inbound_runtime
        with target.transaction(), target.cursor() as cursor:
            verified = commission_mtls_scope(
                cursor, config.mtls, publisher_login=profile.publisher_login,
                worker_login=profile.worker_login, listener_login=profile.listener_login,
                writer_login=profile.writer_login, allocation_expires_at=now + timedelta(minutes=5),
            )
            assert verified is not None
        with psycopg.connect(
            host=target.info.host, port=target.info.port, dbname="hookstride",
            user=listener, password=password, autocommit=True,
        ) as scoped:
            assert scoped.execute(
                "SELECT hookstride_data.mtls_service_target_ready(%s)", (target_id,),
            ).fetchone() == (True,)
            assert scoped.execute(
                "SELECT hookstride_data.mtls_service_target_ready(%s)", (uuid4(),),
            ).fetchone() == (False,)
            assert scoped.execute(
                "SELECT hookstride_data.record_mtls_listener_presence(%s,%s,%s)",
                (writer, "mtls-dev.hookstride.com", now + timedelta(hours=1)),
            ).fetchone() == (True,)
        reconcile_workspace_mtls_requests(target, project.account_id, profile)
        credential.refresh_from_db()
        assert credential.required_at
        runtime = ProjectMTLSEntitlement.objects.get(project=project)
        assert runtime.inbound_verified_until and runtime.outbound_verified_until
        assert not runtime.listener_hostname  # Correct role, wrong production SNI.
        target.execute(
            "UPDATE hookstride_data.mtls_listener_presence SET hostname='mtls.hookstride.com'",
        )
        reconcile_workspace_mtls_requests(target, project.account_id, profile)
        runtime.refresh_from_db()
        assert runtime.listener_hostname == profile.listener_hostname
        assert runtime.listener_verified_until > now
        target.execute(
            "UPDATE hookstride_data.mtls_listener_presence SET expires_at=clock_timestamp()",
        )
        reconcile_workspace_mtls_requests(target, project.account_id, profile)
        runtime.refresh_from_db()
        assert not runtime.listener_hostname
        assert runtime.listener_verified_until is None
        assert target.execute(
            "SELECT mtls_required,octet_length(config) FROM hookstride_data.destination_delivery"
            " WHERE project_id=%s AND destination_id=%s",
            (project.pk, endpoint.pk),
        ).fetchone() == (True, 0)
        assert not Endpoint.objects.get(pk=endpoint.pk).is_active
        # Contract loss clears both real scoped receipts, never the sticky
        # required designation. A mismatched profile cannot acknowledge more.
        contract.status = contract.Status.REVOKED
        contract.save(update_fields=["status"])
        reconcile_workspace_mtls_requests(target, project.account_id, profile)
        runtime.refresh_from_db()
        credential.refresh_from_db()
        assert runtime.inbound_verified_until is None
        assert runtime.outbound_verified_until is None
        assert credential.required_at
    finally:
        for role in roles:
            target.execute(sql.SQL("DROP OWNED BY {}").format(sql.Identifier(role)))
            target.execute(sql.SQL("DROP ROLE {}").format(sql.Identifier(role)))
