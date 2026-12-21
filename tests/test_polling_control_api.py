"""Isolated cross-stack rehearsal; production URL configuration stays unchanged."""

import hashlib
import os
from datetime import timedelta
from pathlib import Path
from uuid import uuid4

import psycopg
import pytest
from django.contrib.auth import get_user_model
from django.db import connection, transaction
from django.urls import path
from django.utils import timezone
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo
from rest_framework.test import APIClient

from apps.controlplane.models import AccountMembership, ControlToken
from apps.destinations.polling_control_api import (
    PollingConsumerDetailView,
    PollingConsumerListView,
    PollingCredentialListView,
    PollingCredentialRevokeView,
    PollingCredentialRotateView,
)
from apps.webhooks.models import Account, Endpoint, Project
from tests.project_fixtures import grant_test_team

ROOT = "control/v2/projects/<uuid:project_id>/destinations/<uuid:destination_id>/polling/"
urlpatterns = [
    path(ROOT + "consumers/", PollingConsumerListView.as_view()),
    path(ROOT + "consumers/<uuid:consumer_id>/", PollingConsumerDetailView.as_view()),
    path(ROOT + "consumers/<uuid:consumer_id>/credentials/", PollingCredentialListView.as_view()),
    path(
        ROOT + "consumers/<uuid:consumer_id>/credentials/<uuid:credential_id>/rotate/",
        PollingCredentialRotateView.as_view(),
    ),
    path(
        ROOT + "consumers/<uuid:consumer_id>/credentials/<uuid:credential_id>/revoke/",
        PollingCredentialRevokeView.as_view(),
    ),
]

FUNCTIONS = (
    "polling_control_inventory(uuid,uuid)",
    "polling_control_create_group(uuid,uuid,text,integer)",
    "polling_control_delete_group(uuid,uuid,uuid,text)",
    "polling_control_list_credentials(uuid,uuid,uuid,uuid,integer)",
    "polling_control_issue(uuid,uuid,uuid,bytea,text,boolean,boolean,timestamptz)",
    "polling_control_rotate(uuid,uuid,uuid,uuid,bytea,text,timestamptz)",
    "polling_control_revoke(uuid,uuid,uuid,uuid)",
)


@pytest.mark.django_db(transaction=True)
def test_polling_control_actual_django_and_restricted_go_database(settings):
    dsn = os.environ.get("HOOKSTRIDE_DATA_PLANE_TEST_DATABASE_URL")
    if not dsn or connection.vendor != "postgresql":
        pytest.skip("Requires two disposable loopback PostgreSQL fixtures.")
    params = conninfo_to_dict(dsn)
    assert params["host"] == "127.0.0.1"
    assert params["dbname"] == "hookstride_data_plane_test"
    settings.ROOT_URLCONF = __name__
    role = "polling_fixture_" + uuid4().hex[:16]
    password = "polling-fixture-only"
    with transaction.atomic():
        # This is *only* the disposable Django database's reversible fixture.
        # The application migration retains its existing HTTP-only constraint.
        with connection.cursor() as cursor:
            cursor.execute(
                "ALTER TABLE webhooks_endpoint DROP CONSTRAINT wh_endpoint_http_transport_only"
            )
        suffix = uuid4().hex
        account = Account.objects.create(name="Fixture", slug=suffix)
        project = Project.objects.create(
            account=account, name="Project", slug=suffix, django_admission_epoch=uuid4(),
        )
        other = Project.objects.create(
            account=account, name="Other", slug=uuid4().hex, django_admission_epoch=uuid4(),
        )
        user = get_user_model().objects.create_user(username="dev-" + suffix)
        viewer = get_user_model().objects.create_user(username="viewer-" + suffix)
        AccountMembership.objects.create(account=account, user=user, role="developer")
        AccountMembership.objects.create(account=account, user=viewer, role="viewer")
        dest = Endpoint.objects.create(
            project=project, name="Polling", url="", transport=Endpoint.Transport.POLLING,
        )
        other_dest = Endpoint.objects.create(
            project=other, name="Other polling", url="", transport=Endpoint.Transport.POLLING,
        )

        def authenticated(member):
            _, token = ControlToken.issue(
                user=member, name="Fixture", expires_at=timezone.now() + timedelta(hours=1),
            )
            client = APIClient()
            client.credentials(HTTP_AUTHORIZATION=f"Bearer {token}")
            return client

        client = authenticated(user)
        viewer_client = authenticated(viewer)
        with psycopg.connect(dsn, autocommit=True) as go:
            # Setup only in the verified disposable Go DB; never a real account.
            go.execute(
                (Path(__file__).resolve().parents[1] / "dataplane"
                 / "polling_control_authority.sql").read_text(),
                prepare=False,
            )
            go.execute(
                "ALTER TABLE hookstride_data.destinations "
                "DROP CONSTRAINT go_destination_http_transport_only"
            )
            created_role = False
            try:
                go.execute(
                    """INSERT INTO hookstride_data.projects
                       (id,config_expires_at,polling_admission_epoch)
                       VALUES(%s,clock_timestamp()+interval '5 minutes',gen_random_uuid())""",
                    (project.pk,),
                )
                go.execute(
                    """INSERT INTO hookstride_data.destinations(project_id,id,transport)
                       VALUES(%s,%s,'polling')""",
                    (project.pk, dest.pk),
                )
                go.execute(
                    "SELECT hookstride_data.sync_polling_stream(%s,%s,3)", (project.pk, dest.pk),
                )
                go.execute(sql.SQL(
                    "CREATE ROLE {} LOGIN PASSWORD {} "
                    "NOSUPERUSER NOCREATEROLE NOCREATEDB NOREPLICATION NOBYPASSRLS"
                ).format(sql.Identifier(role), sql.Literal(password)))
                created_role = True
                go.execute(sql.SQL("GRANT USAGE ON SCHEMA hookstride_data TO {}").format(
                    sql.Identifier(role),
                ))
                for function in FUNCTIONS:
                    # Function names and signatures are static code, not request input.
                    go.execute(sql.SQL("GRANT EXECUTE ON FUNCTION hookstride_data.{} TO {}").format(
                        sql.SQL(function), sql.Identifier(role),
                    ))
                settings.GO_POLLING_CONTROL_DATABASE_URL = make_conninfo(
                    dsn, user=role, password=password,
                )

                root = (
                    f"/control/v2/projects/{project.pk}/destinations/{dest.pk}/polling/consumers/"
                )
                cross = (
                    f"/control/v2/projects/{project.pk}/destinations/{other_dest.pk}/"
                    "polling/consumers/"
                )
                assert client.get(cross).status_code == 404
                assert viewer_client.post(
                    root, {"name": "viewer"}, format="json",
                ).status_code == 403
                assert client.post(
                    root, {"name": "bad", "plan": "team"}, format="json",
                ).status_code == 400
                first = client.post(root, {"name": "first"}, format="json")
                assert first.status_code == 201, first.content
                group = first.json()["id"]
                assert client.post(root, {"name": "free-extra"}, format="json").status_code == 409

                # Upgrade to Team, but published limit still three; no
                # permissions can be invented by a frontend plan selector.
                grant_test_team(account, project)
                second = client.post(root, {"name": "second"}, format="json")
                assert second.status_code == 201, second.content
                assert client.post(root, {"name": "third"}, format="json").status_code == 201
                assert client.post(root, {"name": "fourth"}, format="json").status_code == 409
                listed = viewer_client.get(root)
                assert listed.status_code == 200
                assert listed.json()["group_count"] == 3
                assert listed.json()["group_limit"] == 3

                credentials = root + group + "/credentials/"
                assert viewer_client.post(credentials, {}, format="json").status_code == 403
                issued = client.post(
                    credentials, {"allow_read": True, "allow_ack": False}, format="json",
                )
                assert issued.status_code == 201, issued.content
                original = issued.json()
                token = original["token"]
                assert token.startswith("whpc_") and len(token) == 69
                assert issued["Cache-Control"] == "private, no-store"
                metadata = viewer_client.get(credentials)
                assert metadata.status_code == 200
                assert token not in metadata.content.decode()
                assert "digest" not in metadata.content.decode()
                assert metadata.json()["results"][0]["id"] == original["id"]
                invalid = root + second.json()["id"] + "/credentials/" + original["id"] + "/rotate/"
                assert client.post(invalid, {}, format="json").status_code == 404
                rotated = client.post(
                    credentials + original["id"] + "/rotate/", {"expires_days": 30}, format="json",
                )
                assert rotated.status_code == 201, rotated.content
                replacement = rotated.json()
                assert replacement["token"] != token
                assert replacement["allow_read"] is True and replacement["allow_ack"] is False
                digest = hashlib.sha256(token.encode()).digest()
                with pytest.raises(psycopg.Error) as rejected:
                    go.execute("SELECT hookstride_data.poll_with_credential(%s,%s,%s,%s,1)",
                               (digest, project.pk, dest.pk, group))
                assert rejected.value.sqlstate == "HSP03"
                new_digest = hashlib.sha256(replacement["token"].encode()).digest()
                assert go.execute(
                    "SELECT * FROM hookstride_data.poll_with_credential(%s,%s,%s,%s,1)",
                    (new_digest, project.pk, dest.pk, group),
                ).fetchall() == []
                with pytest.raises(psycopg.Error) as denied:
                    go.execute("SELECT hookstride_data.ack_with_credential(%s,%s,%s,%s,0)",
                               (new_digest, project.pk, dest.pk, group))
                assert denied.value.sqlstate == "HSP03"
                assert client.post(
                    credentials + replacement["id"] + "/revoke/", {}, format="json",
                ).status_code == 204
                assert client.delete(
                    root + group + "/", {"confirmation_name": "wrong"}, format="json",
                ).status_code == 404
                assert client.delete(
                    root + group + "/", {"confirmation_name": "first"}, format="json",
                ).status_code == 204
                assert client.get(root).json()["group_count"] == 2
                assert token not in client.get(root).content.decode()

                # Accidentally configuring an owner/privileged DSN fails
                # closed without exposing details or widening privileges.
                settings.GO_POLLING_CONTROL_DATABASE_URL = dsn
                assert client.get(root).status_code == 503
            finally:
                go.execute(
                    "DELETE FROM hookstride_data.polling_credentials WHERE project_id=%s",
                    (project.pk,),
                )
                go.execute(
                    "DELETE FROM hookstride_data.polling_consumers WHERE project_id=%s",
                    (project.pk,),
                )
                go.execute(
                    "DELETE FROM hookstride_data.polling_streams WHERE project_id=%s",
                    (project.pk,),
                )
                go.execute(
                    "DELETE FROM hookstride_data.destinations WHERE project_id=%s", (project.pk,),
                )
                go.execute("DELETE FROM hookstride_data.projects WHERE id=%s", (project.pk,))
                go.execute(
                    "ALTER TABLE hookstride_data.destinations ADD CONSTRAINT "
                    "go_destination_http_transport_only CHECK (transport='http')"
                )
                if created_role:
                    go.execute(sql.SQL("DROP OWNED BY {}").format(sql.Identifier(role)))
                    go.execute(sql.SQL("DROP ROLE {}").format(sql.Identifier(role)))
        transaction.set_rollback(True)
