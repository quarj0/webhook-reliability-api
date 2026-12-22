"""Exercise trusted reference lifecycle against the real disposable Go schema."""

import os
from urllib.parse import urlsplit
from uuid import uuid4

import psycopg
import pytest
from django.test import override_settings
from psycopg import sql
from psycopg.conninfo import make_conninfo

from apps.controlplane.go_inbound_sync import (
    seal_managed_source_projection,
    sync_inbound_sources,
    sync_trusted_reference_generation,
)
from apps.controlplane.go_project_sync import sync_destinations
from apps.ingress.control_api import delete_workspace_reference_binding
from apps.ingress.models import IncomingSource, ReferenceBinding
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

            def project_sources(rollout):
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
                    expected_epoch = activation if rollout else None
                    assert cur.fetchone() == (rollout, rollout, rollout, expected_epoch)

            project_sources(True)
            project_sources(False)
            with override_settings(
                GO_TRUSTED_REFERENCE_DATABASE_URL=make_conninfo(dsn, user=role, password=password),
                GO_TRUSTED_REFERENCE_TARGET_ID=str(database_id),
            ):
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
