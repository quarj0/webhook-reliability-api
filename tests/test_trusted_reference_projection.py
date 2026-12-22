"""Exercise cold paused bindings against the real disposable Go schema."""

import os
from urllib.parse import urlsplit
from uuid import uuid4

import psycopg
import pytest
from django.test import override_settings

from apps.controlplane.go_inbound_sync import sync_trusted_reference_generation
from apps.controlplane.go_project_sync import sync_destinations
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
