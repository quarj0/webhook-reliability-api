"""Exercise trusted reference lifecycle against the real disposable Go schema."""

import os
from hashlib import sha256
from unittest.mock import patch
from urllib.parse import urlsplit
from uuid import uuid4

import httpx
import psycopg
import pytest
from django.core.cache import cache
from django.test import override_settings
from psycopg import sql
from psycopg.conninfo import make_conninfo

from apps.controlplane.go_inbound_sync import (
    seal_managed_source_projection,
    sync_inbound_sources,
    sync_trusted_reference_generation,
)
from apps.controlplane.go_project_sync import sync_destinations
from apps.ingress.control_api import (
    _go_reference_setup_available,
    delete_workspace_reference_binding,
)
from apps.ingress.models import IncomingSource, ReferenceBinding
from apps.ingress.reference_store import publish_reference_binding, reference_publication_ready
from apps.webhooks.models import Account, Endpoint, Project


@pytest.mark.django_db
@override_settings(WEBHOOK_INGRESS_ENCRYPTION_KEY="YWFhYWFhYWFhYWFhYWFhYWFhYWFhYWFhYWFhYWFhYWE=")
def test_unprojected_paused_destination_preserves_binding_without_enabling_delivery():
    dsn = os.environ.get("HOOKSTRIDE_DATA_PLANE_TEST_DATABASE_URL")
    if not dsn:
        pytest.skip("Requires the disposable Go PostgreSQL fixture")
    parsed = urlsplit(dsn)
    assert parsed.hostname == "127.0.0.1" and parsed.path == "/hookstride_data_plane_test"

    owner = Account.objects.create(name="Reference fixture", slug="reference-projection-fixture")
    project = Project.objects.create(account=owner, name="Reference", slug="reference")
    source = IncomingSource.objects.create(
        project=project, name="Trusted reference", provider="custom", routing="reference",
        signing_secret="local-fixture-only", go_managed=True,
    )
    destination = Endpoint.objects.create(
        project=project, name="Resume later", url="https://example.test/reference", is_active=False,
    )
    binding = ReferenceBinding.objects.create(
        source=source, endpoint=destination, reference="EXACT-REFERENCE",
    )
    activation = uuid4()
    with psycopg.connect(dsn) as target, target.cursor() as cur:
        cur.execute(
            "INSERT INTO hookstride_data.projects(id,active) VALUES(%s,true)", (project.pk,),
        )
        cur.execute(
            """INSERT INTO hookstride_data.managed_inbound_authority
               (project_id,activation_id,expires_at)
               VALUES(%s,%s,clock_timestamp()+interval '10 minutes')""", (project.pk, activation),
        )
        cur.execute(
            """INSERT INTO hookstride_data.inbound_source_configs(id,project_id,config,expires_at)
               VALUES(%s,%s,%s,clock_timestamp()+interval '10 minutes')""",
            (source.pk, project.pk, b"fixture-reference-only"),
        )
        cur.execute("SELECT 1 FROM hookstride_data.destinations WHERE project_id=%s", (project.pk,))
        assert cur.fetchone() is None
        assert sync_trusted_reference_generation(cur, project.pk, {source.pk}, {source.pk})
        cur.execute(
            """SELECT d.active,d.transport,b.binding_id FROM hookstride_data.destinations d
               JOIN hookstride_data.inbound_reference_bindings b
                   ON (b.project_id,b.destination_id)=(d.project_id,d.id)
               WHERE b.project_id=%s AND b.source_id=%s AND b.reference=%s""",
            (project.pk, source.pk, binding.reference),
        )
        assert cur.fetchone() == (False, "http", binding.pk)
        # A later normal projection, not the placeholder, enables delivery.
        sync_destinations(cur, project.pk, [(destination.pk, destination.name)])
        assert sync_trusted_reference_generation(cur, project.pk, {source.pk}, {source.pk})
        cur.execute(
            """SELECT d.active,d.name,b.binding_id FROM hookstride_data.destinations d
               JOIN hookstride_data.inbound_reference_bindings b
                   ON (b.project_id,b.destination_id)=(d.project_id,d.id)
               WHERE b.project_id=%s AND b.source_id=%s AND b.reference=%s""",
            (project.pk, source.pk, binding.reference),
        )
        assert cur.fetchone() == (True, destination.name, binding.pk)
        target.rollback()



@pytest.mark.django_db
@override_settings(WEBHOOK_INGRESS_ENCRYPTION_KEY="YWFhYWFhYWFhYWFhYWFhYWFhYWFhYWFhYWFhYWFhYWE=")
def test_rollout_off_allows_authorized_retirement_and_reprojects_without_reviving_binding():
    dsn = os.environ.get("HOOKSTRIDE_DATA_PLANE_TEST_DATABASE_URL")
    if not dsn:
        pytest.skip("Requires the disposable Go PostgreSQL fixture")
    parsed = urlsplit(dsn)
    assert parsed.hostname == "127.0.0.1" and parsed.path == "/hookstride_data_plane_test"
    owner = Account.objects.create(name="Rollout fixture", slug="reference-rollout-fixture")
    project = Project.objects.create(
        account=owner, name="Reference lifecycle", slug="reference-lifecycle",
        django_admission_epoch=uuid4(),
    )
    source = IncomingSource.objects.create(
        project=project, name="Trusted reference", provider="custom", routing="reference",
        signing_secret="disposable-reference-signing-fixture", go_managed=True,
    )
    destination = Endpoint.objects.create(
        project=project, name="Delivery", url="https://example.test/reference",
    )
    removed = ReferenceBinding.objects.create(
        source=source, endpoint=destination, reference="REMOVED",
    )
    retained = ReferenceBinding.objects.create(
        source=source, endpoint=destination, reference="RETAINED",
    )
    activation = uuid4()
    role = "reference_test_" + uuid4().hex[:12]
    password = "reference-disposable-publisher-only"
    with psycopg.connect(dsn, autocommit=True) as target, target.cursor() as cur:
        cur.execute("SELECT id FROM hookstride_data.workspace_escrow_authority WHERE singleton")
        database_id = cur.fetchone()[0]
        cur.execute(sql.SQL("CREATE ROLE {} LOGIN PASSWORD {}").format(
            sql.Identifier(role), sql.Literal(password),
        ))
        try:
            cur.execute(sql.SQL("GRANT USAGE ON SCHEMA hookstride_data TO {}").format(
                sql.Identifier(role),
            ))
            cur.execute(sql.SQL(
                "GRANT EXECUTE ON FUNCTION hookstride_data.retire_trusted_reference_binding"
                "(uuid,uuid,uuid,uuid,uuid,uuid,text) TO {}",
            ).format(sql.Identifier(role)))
            cur.execute(
                "INSERT INTO hookstride_data.projects(id,active) VALUES(%s,true)", (project.pk,),
            )
            cur.execute(
                """INSERT INTO hookstride_data.workspace_intake_projects
                   (project_id,workspace_id) VALUES(%s,%s)""", (project.pk, owner.pk),
            )
            cur.execute(
                """INSERT INTO hookstride_data.managed_inbound_authority
                   (project_id,activation_id,expires_at)
                   VALUES(%s,%s,clock_timestamp()+interval '10 minutes')""",
                (project.pk, activation),
            )
            sync_destinations(cur, project.pk, [(destination.pk, destination.name)])

            def project_sources(rollout, *, supported=True):
                with override_settings(GO_TRUSTED_REFERENCE_ROLLOUT=rollout), target.transaction():
                    active_ids, inert_ids = set(), set()
                    configs, revisions = seal_managed_source_projection(
                        project.pk, b"a" * 32, fleet=True, trusted_reference_ids=active_ids,
                        trusted_reference_inert_ids=inert_ids,
                    )
                    assert active_ids == ({source.pk} if rollout else set())
                    assert inert_ids == (set() if rollout else {source.pk})
                    assert sync_inbound_sources(
                        cur, project.pk, configs, revisions=revisions,
                        trusted_reference_ids=active_ids, trusted_reference_inert_ids=inert_ids,
                    )
                    cur.execute(
                        """SELECT octet_length(config)>0,expires_at>clock_timestamp(),
                                  trusted_reference_mode,trusted_reference_published_epoch
                           FROM hookstride_data.inbound_source_configs
                           WHERE id=%s AND project_id=%s""",
                        (source.pk, project.pk),
                    )
                    live = rollout and supported
                    expected_epoch = activation if live else None
                    assert cur.fetchone() == (live, live, live, expected_epoch)

            # Django may lead its Go schema during an ordinary rolling update.
            # Simulate that exact schema boundary without committing DDL changes.
            with target.transaction(force_rollback=True):
                cur.execute(
                    "ALTER FUNCTION hookstride_data.trusted_reference_publisher_ready(uuid)"
                    " RENAME TO disposable_readiness_missing",
                )
                project_sources(True, supported=False)
            project_sources(True)
            project_sources(False)
            publisher_dsn = make_conninfo(dsn, user=role, password=password)
            def ready(dsn=publisher_dsn, target=database_id):
                with override_settings(
                    GO_TRUSTED_REFERENCE_DATABASE_URL=dsn,
                    GO_TRUSTED_REFERENCE_TARGET_ID=str(target),
                ):
                    return reference_publication_ready()

            # Neither syntactically valid credentials nor one write grant can
            # advertise readiness; use a read-only connection to verify both.
            assert not ready()
            cur.execute(sql.SQL(
                "GRANT EXECUTE ON FUNCTION"
                " hookstride_data.trusted_reference_publisher_ready(uuid) TO {}",
            ).format(sql.Identifier(role)))
            assert not ready()
            cur.execute(sql.SQL(
                "GRANT EXECUTE ON FUNCTION hookstride_data.publish_trusted_reference_binding"
                "(uuid,uuid,uuid,uuid,uuid,uuid,text) TO {}",
            ).format(sql.Identifier(role)))
            assert ready()
            # An edge or proxy without every exact marker cannot enable setup;
            # a warm real edge receipt cannot hide a database grant revocation.
            edge_origin = f"https://{uuid4().hex}.isolated-reference.test"
            edge_cache_key = "go-trusted-reference:" + sha256(edge_origin.encode()).hexdigest()
            edge_headers = {
                "X-Hookstride-Data-Plane": "go",
                "X-Hookstride-Managed-Ingress": "1",
                "X-Hookstride-Trusted-Reference": "v1",
            }

            def probe(request):
                assert request.method == "POST"
                assert request.url.path == "/ingest/v2/00000000-0000-0000-0000-000000000000/"
                assert request.content == b""
                assert request.headers.get("Authorization") is None
                return httpx.Response(404, headers=edge_headers)

            with httpx.Client(transport=httpx.MockTransport(probe)) as client, patch(
                "apps.ingress.control_api._ingress_edge", client,
            ), override_settings(
                GO_TRUSTED_REFERENCE_DATABASE_URL=publisher_dsn,
                GO_TRUSTED_REFERENCE_TARGET_ID=str(database_id),
            ):
                cache.delete(edge_cache_key)
                assert _go_reference_setup_available(project, edge_origin, fresh_edge=True)
                edge_headers["X-Hookstride-Data-Plane"] = "proxy"
                assert not _go_reference_setup_available(project, edge_origin, fresh_edge=True)
                edge_headers["X-Hookstride-Data-Plane"] = "go"
                assert _go_reference_setup_available(project, edge_origin, fresh_edge=True)
                cur.execute(sql.SQL(
                    "GRANT SELECT ON hookstride_data.projects TO {}",
                ).format(sql.Identifier(role)))
                assert not _go_reference_setup_available(project, edge_origin)
                cur.execute(sql.SQL(
                    "REVOKE SELECT ON hookstride_data.projects FROM {}",
                ).format(sql.Identifier(role)))
                assert _go_reference_setup_available(project, edge_origin)
                cache.delete(edge_cache_key)
            assert not ready(target=uuid4())
            assert not ready(dsn=dsn)
            cur.execute(sql.SQL("GRANT SELECT ON hookstride_data.projects TO {}").format(
                sql.Identifier(role),
            ))
            assert not ready()
            cur.execute(sql.SQL("REVOKE SELECT ON hookstride_data.projects FROM {}").format(
                sql.Identifier(role),
            ))
            assert ready()
            cur.execute(sql.SQL(
                "REVOKE EXECUTE ON FUNCTION hookstride_data.publish_trusted_reference_binding"
                "(uuid,uuid,uuid,uuid,uuid,uuid,text) FROM {}",
            ).format(sql.Identifier(role)))
            assert not ready()
            with override_settings(
                GO_TRUSTED_REFERENCE_ROLLOUT=False,
                GO_TRUSTED_REFERENCE_DATABASE_URL=publisher_dsn,
                GO_TRUSTED_REFERENCE_TARGET_ID=str(database_id),
            ):
                with patch("apps.ingress.reference_store._write_reference") as writer:
                    assert not publish_reference_binding(
                        workspace=owner.pk, project=project.pk, source=source.pk,
                        destination=destination.pk, binding=removed.pk, reference=removed.reference,
                    )
                    writer.assert_not_called()
                assert delete_workspace_reference_binding(project, removed.pk).status_code == 204
            assert not ReferenceBinding.objects.filter(pk=removed.pk).exists()
            # A stale Django snapshot must also be fenced by the immutable
            # binding tombstone after the source is commissioned again.
            ReferenceBinding.objects.create(
                id=removed.pk, source=source, endpoint=destination, reference=removed.reference,
            )
            project_sources(True)
            cur.execute(
                """SELECT reference,binding_id FROM hookstride_data.inbound_reference_bindings
                   WHERE project_id=%s AND source_id=%s ORDER BY reference""",
                (project.pk, source.pk),
            )
            assert cur.fetchall() == [(retained.reference, retained.pk)]
            cur.execute(
                """SELECT project_id,source_id FROM hookstride_data.inbound_reference_tombstones
                   WHERE binding_id=%s""", (removed.pk,),
            )
            assert cur.fetchone() == (project.pk, source.pk)
        finally:
            cur.execute(
                "DELETE FROM hookstride_data.destinations WHERE project_id=%s", (project.pk,),
            )
            cur.execute(
                "DELETE FROM hookstride_data.workspace_intake_projects WHERE project_id=%s",
                (project.pk,),
            )
            cur.execute("DELETE FROM hookstride_data.projects WHERE id=%s", (project.pk,))
            cur.execute(sql.SQL("DROP OWNED BY {}").format(sql.Identifier(role)))
            cur.execute(sql.SQL("DROP ROLE {}").format(sql.Identifier(role)))
