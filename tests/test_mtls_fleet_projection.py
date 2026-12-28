"""Real disposable Django-to-Go scope publication and fail-closed refresh."""

import base64
import hashlib
import json
import os
import subprocess
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from uuid import uuid4

import psycopg
import pytest
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from django.core.management.base import CommandError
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
from apps.controlplane.models import ProjectSubscription
from apps.destinations.management.commands.prepare_mtls_staging_runtime import Command
from apps.destinations.management.commands.verify_mtls_staging_projection import checked_projection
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
from apps.destinations.mtls_entitlement import binding_fields, mtls_contract
from apps.webhooks.models import Endpoint
from tests.enterprise_fixtures import enterprise_contract
from tests.test_destination_mtls_preparation import identity
from tests.test_go_project_sync import go_intake, staging_project  # noqa: F401


@pytest.fixture
def mtls_go_target(go_intake):  # noqa: F811
    # The common Go fixture intentionally starts without gated owner DDL.
    # Isolate the genuine delivery-authority install to its own database.
    _, root_dsn = go_intake
    db = "hookstride_mtls_scope_" + uuid4().hex[:16]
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
@pytest.mark.parametrize("plan", ["enterprise", "flex", "team"])
def test_mtls_scoped_fleet_projection_and_revoke(
    staging_project,  # noqa: F811
    mtls_go_target,
    settings,
    monkeypatch,
    plan,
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
    sub = None
    if plan == "enterprise":
        contract = enterprise_contract(project.account, expires_at=now + timedelta(hours=1))
    else:
        sub = ProjectSubscription.objects.create(
            project=project,
            plan_code=plan,
            provider=ProjectSubscription.Provider.DIRECT,
            current_period_end=now + timedelta(hours=1) if plan == "team" else None,
            metadata={"flex_credits": 25000},
        )
        contract = mtls_contract(project, now=now)
    assert contract is not None
    material = identity()
    meta = validate_client_identity(**material, now=now)
    generation = uuid4()
    cred = EndpointMTLSCredential.objects.create(
        endpoint=endpoint,
        **binding_fields(contract),
        generation=generation,
        certificate_fingerprint=meta.fingerprint,
        receiver_url_digest=receiver_url_digest(endpoint.url),
        valid_from=meta.valid_from,
        valid_until=meta.valid_until,
        credential_ciphertext=encrypt_client_identity(
            endpoint,
            generation,
            **binding_fields(contract),
            **material,
        ),
    )
    external, internal = (hashlib.sha256(uuid4().bytes).hexdigest() for _ in range(2))
    InboundMTLSCredential.objects.create(
        project=project,
        account=project.account,
        environment=project.environment,
        name="Fixture",
        **binding_fields(contract),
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
    worker_role = f"mtls_worker_fixture_{uuid4().hex[:14]}"
    monkeypatch.setenv("HOOKSTRIDE_GO_STAGING_MTLS_PUBLISHER_LOGIN", "1")
    target = mtls_go_target
    with target.cursor() as cursor:
        cursor.execute(sql.SQL("CREATE ROLE {} NOLOGIN").format(sql.Identifier(role)))
        cursor.execute(sql.SQL("CREATE ROLE {} NOLOGIN").format(sql.Identifier(auth_role)))
        cursor.execute(sql.SQL("CREATE ROLE {} NOLOGIN").format(sql.Identifier(worker_role)))
        for name, signature in (
            (worker_role, "verify_mtls_delivery_claim(uuid,uuid,uuid,uuid,uuid,uuid,bytea)"),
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
        other_snapshot = read_locked_configuration(other.pk, key, None, fleet=True).mtls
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
        command._prepare(target, role, options)
        command._prepare(target, role, {**options, "destination": None, "inbound": True})
        cred.refresh_from_db()
        grant = ProjectMTLSEntitlement.objects.get(project=project)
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
        monkeypatch.delenv("HOOKSTRIDE_GO_STAGING_MTLS_PUBLISHER_LOGIN", raising=False)
        disabled = snapshot()
        assert {pk for pk, _ in disabled.delivery} == {normal.pk}
        assert disabled.mtls.required[0].ciphertext == b""
        assert not disabled.mtls.inbound_runtime
        monkeypatch.setenv("HOOKSTRIDE_GO_STAGING_MTLS_PUBLISHER_LOGIN", "1")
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
        if sub is None:
            cred.revoked_at = timezone.now()
            cred.credential_ciphertext = ""
            cred.save(update_fields=["revoked_at", "credential_ciphertext"])
            contract.status = contract.Status.REVOKED
            contract.save(update_fields=["status"])
        else:
            # Simulate the exact plan downgrade made by a reconciled full refund.
            # Do not revoke the credential manually: authority loss must fence it.
            ProjectSubscription.objects.filter(pk=sub.pk).update(plan_code="free")
        revoked = snapshot()
        assert {pk for pk, _ in revoked.delivery} == {normal.pk}
        assert revoked.mtls.required[0].ciphertext == b""
        assert revoked.mtls.inbound_runtime and not revoked.mtls.inbound
        publish(revoked)
        assert not checked_projection(target, **projection)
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
        if sub is not None:
            ProjectSubscription.objects.filter(pk=sub.pk).update(plan_code=plan)
            resurrected = snapshot()
            assert resurrected.mtls.required[0].ciphertext == b""
            assert not resurrected.mtls.inbound
            publish(resurrected)
            assert not checked_projection(target, **projection)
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


def test_inbound_mtls_readiness_execute_only_exact_target(mtls_go_target):
    """Actual restricted login and pinned scope; no direct project/key access."""
    target = mtls_go_target
    target.execute(Path("dataplane/inbound_mtls_readiness.sql").read_text())
    reader, writer, publisher, outsider = (f"mtls_ready_{uuid4().hex[:14]}" for _ in range(4))
    roles = (reader, writer, publisher, outsider)
    password = "disposable-readiness-fixture-only"
    proof = "lookup_inbound_mtls_binding(bytea,bytea,boolean,bytea,uuid,uuid,text,uuid)"
    readiness = "check_inbound_mtls_readiness(uuid,uuid,uuid,uuid,bigint,uuid)"
    for role in roles:
        target.execute(sql.SQL("CREATE ROLE {} LOGIN PASSWORD {}").format(
            sql.Identifier(role), sql.Literal(password),
        ))
        target.execute(sql.SQL("GRANT USAGE ON SCHEMA hookstride_data TO {}").format(
            sql.Identifier(role),
        ))
    try:
        for role, signature in (
            (reader, proof),
            (writer, proof),
            (reader, readiness),
            (
                publisher,
                "publish_inbound_mtls_binding(uuid,uuid,bytea,bytea,bytea,uuid,timestamptz)",
            ),
            (publisher, "revoke_missing_inbound_mtls_bindings(uuid,uuid,bytea[])"),
        ):
            target.execute(sql.SQL(
                f"GRANT EXECUTE ON FUNCTION hookstride_data.{signature} TO {{}}"
            ).format(sql.Identifier(role)))
        assert target.execute(
            "SELECT NOT has_function_privilege(%s,%s,'EXECUTE')",
            (writer, f"hookstride_data.{readiness}"),
        ).fetchone() == (True,)
        target_id = target.execute(
            "SELECT id FROM hookstride_data.workspace_escrow_authority WHERE singleton"
        ).fetchone()[0]
        workspace, project, allocation, handoff = (uuid4() for _ in range(4))
        target.execute(
            """INSERT INTO hookstride_data.projects(id,active,config_generation,config_expires_at)
               VALUES(%s,true,1,now()+interval '5 minutes')""", (project,),
        )
        target.execute(
            """INSERT INTO hookstride_data.workspace_intake_grants
               (workspace_id,month,allocated,expires_at,allocation_id,allocation_epoch)
               VALUES(%s,date_trunc('month',now() AT TIME ZONE 'UTC')::date,100,
                   now()+interval '5 minutes',%s,1)""", (workspace, allocation),
        )
        target.execute(
            "INSERT INTO hookstride_data.workspace_intake_projects(project_id,workspace_id)"
            " VALUES(%s,%s)", (project, workspace),
        )
        target.execute(
            "INSERT INTO hookstride_data.workspace_intake_grant_projects(allocation_id,project_id)"
            " VALUES(%s,%s)", (allocation, project),
        )
        target.execute(
            """UPDATE hookstride_data.projects SET delivery_authority_login=to_regrole(%s)::oid,
               delivery_publisher_login=to_regrole(%s)::oid,delivery_authority_epoch=1,
               delivery_authority_allocation_id=%s,delivery_authority_grant_epoch=1,
               delivery_authority_handoff_epoch=%s WHERE id=%s""",
            (writer, publisher, allocation, handoff, project),
        )
        target.execute(
            """INSERT INTO hookstride_data.mtls_runtime_authority(
               project_id,workspace_id,publisher_login,worker_login,listener_login,
               ingress_writer_login,inbound_enabled,expires_at)
               VALUES(%s,%s,to_regrole(%s)::oid,to_regrole(%s)::oid,to_regrole(%s)::oid,
               to_regrole(%s)::oid,true,now()+interval '5 minutes')""",
            (project, workspace, publisher, writer, reader, writer),
        )
        dsn = make_conninfo(target.info.dsn, user=reader, password=password)
        with psycopg.connect(dsn, autocommit=True) as restricted:
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                restricted.execute("SELECT id FROM hookstride_data.projects")
            query = "SELECT hookstride_data.check_inbound_mtls_readiness(%s,%s,%s,%s,%s,%s)"
            exact = (workspace, project, target_id, allocation, 1, handoff)
            assert restricted.execute(query, exact).fetchone() == (True,)
            for index, wrong in enumerate((uuid4(), uuid4(), uuid4(), uuid4(), 2, uuid4())):
                args = list(exact)
                args[index] = wrong
                assert restricted.execute(query, args).fetchone() == (False,)
            target.execute(sql.SQL("GRANT SELECT(id) ON hookstride_data.projects TO {}").format(
                sql.Identifier(reader),
            ))
            assert restricted.execute(query, exact).fetchone() == (False,)
            target.execute(sql.SQL("REVOKE SELECT(id) ON hookstride_data.projects FROM {}").format(
                sql.Identifier(reader),
            ))
            assert restricted.execute(query, exact).fetchone() == (True,)
            target.execute(sql.SQL("GRANT {} TO {}").format(
                sql.Identifier(writer), sql.Identifier(reader),
            ))
            assert restricted.execute(query, exact).fetchone() == (False,)
            target.execute(sql.SQL("REVOKE {} FROM {}").format(
                sql.Identifier(writer), sql.Identifier(reader),
            ))
            assert restricted.execute(query, exact).fetchone() == (True,)
            target.execute(sql.SQL(
                f"GRANT EXECUTE ON FUNCTION hookstride_data.{proof} TO {{}} WITH GRANT OPTION"
            ).format(sql.Identifier(reader)))
            assert restricted.execute(query, exact).fetchone() == (False,)
            target.execute(sql.SQL(
                f"REVOKE GRANT OPTION FOR EXECUTE ON FUNCTION hookstride_data.{proof} FROM {{}}"
            ).format(sql.Identifier(reader)))
            assert restricted.execute(query, exact).fetchone() == (True,)
            target.execute(
                "CREATE FUNCTION hookstride_data.readiness_fixture_unrelated() RETURNS boolean "
                "LANGUAGE sql SECURITY DEFINER SET search_path TO pg_catalog AS 'SELECT true'"
            )
            target.execute(
                "REVOKE ALL ON FUNCTION hookstride_data.readiness_fixture_unrelated() FROM PUBLIC"
            )
            target.execute(sql.SQL(
                "GRANT EXECUTE ON FUNCTION hookstride_data.readiness_fixture_unrelated() TO {}"
            ).format(sql.Identifier(reader)))
            assert restricted.execute(query, exact).fetchone() == (False,)
            target.execute("DROP FUNCTION hookstride_data.readiness_fixture_unrelated()")
            assert restricted.execute(query, exact).fetchone() == (True,)
            # Neither the dedicated reader nor the execute-only publisher
            # may be assumed by an unrelated nonsuperuser login.
            for privileged in (reader, publisher):
                target.execute(sql.SQL("GRANT {} TO {}").format(
                    sql.Identifier(privileged), sql.Identifier(outsider),
                ))
                assert restricted.execute(query, exact).fetchone() == (False,)
                target.execute(sql.SQL("REVOKE {} FROM {}").format(
                    sql.Identifier(privileged), sql.Identifier(outsider),
                ))
                assert restricted.execute(query, exact).fetchone() == (True,)
            # Go and the Django control database may share a database, never
            # authority. Column-only and sequence grants in any other schema
            # must be detected, not hidden by a table-only check.
            target.execute("CREATE TABLE public.mtls_readiness_fixture_sensitive(id integer)")
            target.execute("CREATE SEQUENCE public.mtls_readiness_fixture_sequence")
            for role in (reader, publisher, writer):
                target.execute(sql.SQL(
                    "GRANT SELECT(id) ON public.mtls_readiness_fixture_sensitive TO {}"
                ).format(sql.Identifier(role)))
                assert restricted.execute(query, exact).fetchone() == (False,)
                target.execute(sql.SQL(
                    "REVOKE SELECT(id) ON public.mtls_readiness_fixture_sensitive FROM {}"
                ).format(sql.Identifier(role)))
                assert restricted.execute(query, exact).fetchone() == (True,)
                target.execute(sql.SQL(
                    "GRANT USAGE ON SEQUENCE public.mtls_readiness_fixture_sequence TO {}"
                ).format(sql.Identifier(role)))
                assert restricted.execute(query, exact).fetchone() == (False,)
                target.execute(sql.SQL(
                    "REVOKE USAGE ON SEQUENCE public.mtls_readiness_fixture_sequence FROM {}"
                ).format(sql.Identifier(role)))
                assert restricted.execute(query, exact).fetchone() == (True,)
            target.execute(
                "CREATE FUNCTION public.mtls_readiness_fixture_unrelated() RETURNS boolean "
                "LANGUAGE sql SECURITY DEFINER SET search_path TO pg_catalog AS 'SELECT true'"
            )
            target.execute(
                "REVOKE ALL ON FUNCTION public.mtls_readiness_fixture_unrelated() FROM PUBLIC"
            )
            for role in (reader, publisher, writer):
                target.execute(sql.SQL(
                    "GRANT EXECUTE ON FUNCTION public.mtls_readiness_fixture_unrelated() TO {}"
                ).format(sql.Identifier(role)))
                assert restricted.execute(query, exact).fetchone() == (False,)
                target.execute(sql.SQL(
                    "REVOKE EXECUTE ON FUNCTION public.mtls_readiness_fixture_unrelated() FROM {}"
                ).format(sql.Identifier(role)))
                assert restricted.execute(query, exact).fetchone() == (True,)
            target.execute(sql.SQL("ALTER ROLE {} VALID UNTIL '2000-01-01'").format(
                sql.Identifier(writer),
            ))
            assert restricted.execute(query, exact).fetchone() == (False,)
            target.execute(sql.SQL("ALTER ROLE {} VALID UNTIL 'infinity'").format(
                sql.Identifier(writer),
            ))
            assert restricted.execute(query, exact).fetchone() == (True,)
            target.execute(sql.SQL(
                f"REVOKE EXECUTE ON FUNCTION hookstride_data.{proof} FROM {{}}"
            ).format(sql.Identifier(writer)))
            assert restricted.execute(query, exact).fetchone() == (False,)
    finally:
        for role in roles:
            target.execute(sql.SQL("DROP OWNED BY {}").format(sql.Identifier(role)))
            target.execute(sql.SQL("DROP ROLE {}").format(sql.Identifier(role)))
