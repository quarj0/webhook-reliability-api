"""Actual scoped source/route inventory and existing resource writes."""
from datetime import timedelta
from threading import Thread
from unittest.mock import patch
from uuid import uuid4

import pytest
from django.contrib.auth import get_user_model
from django.db import close_old_connections
from django.utils import timezone
from rest_framework.test import APIClient

from apps.controlplane.models import AccountMembership, ControlToken
from apps.ingress import control_api
from apps.ingress.models import (
    EventRoute,
    IncomingReceipt,
    IncomingSource,
    ReferenceRegistrationKey,
)
from apps.webhooks.models import Account, Endpoint, Project

pytestmark = pytest.mark.django_db(transaction=True)


@pytest.fixture
def fixture(settings):
    settings.WEBHOOK_INGRESS_ENABLED = True
    settings.WEBHOOK_INGRESS_ENCRYPTION_KEY = "YWFhYWFhYWFhYWFhYWFhYWFhYWFhYWFhYWFhYWFhYWE="
    account = Account.objects.create(name="Ingress Resource",slug="resource-main")
    project = Project.objects.create(account=account,name="Own",slug="own")
    foreign = Project.objects.create(
        account=Account.objects.create(name="Foreign",slug="resource-foreign"),
        name="Foreign",slug="foreign",
    )
    user = get_user_model().objects.create_user(username="resource-developer")
    member = AccountMembership.objects.create(account=account,user=user,role="developer")
    token, raw = ControlToken.issue(
        user=user,name="Fixture",expires_at=timezone.now()+timedelta(minutes=10),
    )
    client=APIClient()
    client.credentials(HTTP_AUTHORIZATION="Bearer "+raw)
    own=IncomingSource.objects.create(
        project=project,name="Alpha",provider="custom",routing="rules",
        signing_secret="local-fixture-secret",go_managed=False,
    )
    managed=IncomingSource.objects.create(
        project=project,name="Zulu",provider="custom",routing="rules",
        signing_secret="managed-fixture-secret",go_managed=True,
    )
    outside=IncomingSource.objects.create(
        project=foreign,name="Foreign Source",provider="custom",routing="rules",
        signing_secret="foreign-fixture-secret",
    )
    endpoint=Endpoint.objects.create(project=project,name="Own Endpoint",url="https://example.com/own")
    other=Endpoint.objects.create(project=foreign,name="Other Endpoint",url="https://example.com/other")
    route=EventRoute.objects.create(source=own,endpoint=endpoint,event_pattern="*")
    EventRoute.objects.create(source=outside,endpoint=other,event_pattern="*")
    IncomingReceipt.objects.create(
        source=own,external_id="event-fixture",content_hash="a"*64,original_message_id=uuid4(),
    )
    return project,foreign,member,token,client,own,managed,outside,endpoint,other,route


def path(fixture, suffix, version="v2"):
    return f"/control/{version}/projects/{fixture[0].pk}/incoming/{suffix}"


def test_inventory_scope_pagination_counts_and_unknown_managed_volume(fixture):
    client=fixture[4]
    with patch.object(control_api,"shopify_ingest_origin",return_value=""):
        response=client.get(path(fixture,"sources/?sort=volume&limit=1"))
    assert response.status_code==200,response.data
    data=response.json()
    assert data["source_creation_supported"] is True
    assert response["Cache-Control"]=="private, no-store"
    assert data["count"]==2 and data["provider_counts"]=={"custom":2}
    assert data["sources"][0]["id"]==str(fixture[5].pk)
    assert data["sources"][0]["accepted_24h"]==1
    assert data["sources"][0]["connected_destinations"]==1
    assert data["volume_complete"] is False
    assert data["connection_count_policy"]["default_forwarding"] is False
    response=client.get(path(fixture,"sources/?sort=volume&limit=1&offset=1"))
    assert response.status_code==200,response.data
    row=response.json()["sources"][0]
    assert row["id"]==str(fixture[6].pk) and row["accepted_24h"] is None
    assert "signing_secret" not in row
    response=client.get(path(fixture,f"sources/?source_id={fixture[7].pk}"))
    assert response.status_code==200 and response.json()["count"]==0
    for query in ("limit=0","limit=1&limit=2","offset=1","unknown=1"):
        assert client.get(path(fixture,"sources/?"+query)).status_code==400
    unsafe=client.get(f"/control/v2/projects/{fixture[1].pk}/incoming/sources/")
    assert unsafe.status_code==404


def test_route_inventory_scope_and_legacy_response(fixture):
    client=fixture[4]
    result=client.get(path(fixture,"routes/?limit=1"))
    assert result.status_code==200,result.data
    assert result.json()["count"]==1
    assert result.json()["project_id"]==str(fixture[0].pk)
    assert result.json()["routes"][0]["id"]==str(fixture[10].pk)
    foreign=client.get(path(fixture,f"routes/?source_id={fixture[7].pk}"))
    assert foreign.status_code==200 and foreign.json()["routes"]==[]
    assert foreign.json()["project_id"]==str(fixture[0].pk)
    assert client.get(path(fixture,"routes/?offset=1")).status_code==400
    legacy=client.get(path(fixture,"routes/","v1"))
    assert legacy.status_code==200 and "count" not in legacy.json()
    assert "project_id" not in legacy.json()
    assert "is_source_default" not in legacy.json()["routes"][0]


def test_late_committed_token_revocation_refuses_inventory(fixture):
    token=fixture[3]
    def revoke(project,origin):
        ControlToken.objects.filter(pk=token.pk).update(expires_at=timezone.now()-timedelta(seconds=1))
        return "",()
    with patch.object(control_api,"_native_setup",side_effect=revoke):
        result=fixture[4].get(path(fixture,"sources/"))
    assert result.status_code==401
    assert "sources" not in result.json()


def test_write_rechecks_late_role_and_scope_without_changing_configuration(fixture):
    client,member,source=fixture[4],fixture[2],fixture[5]
    foreign=client.patch(path(fixture,f"sources/{fixture[7].pk}/"),{"name":"bad"},format="json")
    assert foreign.status_code==404
    original=control_api._locked_resource_project
    failures=[]
    def prepare(request,project):
        def downgrade():
            try:
                AccountMembership.objects.filter(pk=member.pk).update(role="viewer")
            except Exception as exc:
                failures.append(type(exc).__name__)
            finally:
                close_old_connections()
        thread=Thread(target=downgrade)
        thread.start()
        thread.join(5)
        assert not thread.is_alive() and not failures
        return original(request,project)
    with patch.object(control_api,"_locked_resource_project",side_effect=prepare):
        response=client.patch(path(fixture,f"sources/{source.pk}/"),{"name":"bad"},format="json")
    assert response.status_code==403,response.data
    source.refresh_from_db()
    assert source.name=="Alpha"
    assert AccountMembership.objects.get(pk=member.pk).role=="viewer"
    assert client.post(path(fixture,"routes/"),{
        "source":str(source.pk),"endpoint":str(fixture[9].pk),"event_pattern":"other.*",
    },format="json").status_code==403


def test_existing_authorized_route_and_source_mutations_preserve_projection(fixture):
    client=fixture[4]
    result=client.patch(path(fixture,f"sources/{fixture[5].pk}/"),{"name":"Renamed"},format="json")
    assert result.status_code==200,result.data
    assert fixture[5].pk==IncomingSource.objects.get(name="Renamed").pk
    refused=client.post(path(fixture,"routes/"),{
        "source":str(fixture[5].pk),"endpoint":str(fixture[9].pk),"event_pattern":"foreign.*",
    },format="json")
    assert refused.status_code==404
    created=client.post(path(fixture,"routes/"),{
        "source":str(fixture[5].pk),"endpoint":str(fixture[8].pk),"event_pattern":"other.*",
    },format="json")
    assert created.status_code==201,created.data
    route=EventRoute.objects.get(pk=created.json()["id"])
    assert route.source_id==fixture[5].pk and route.endpoint_id==fixture[8].pk
    assert not route.is_source_default
    assert route.conditions=={}


def test_registration_inventory_refuses_cross_project_endpoint_even_for_scoped_source(fixture):
    source=IncomingSource.objects.create(
        project=fixture[0],name="Registration",provider="custom",routing="reference",
        signing_secret="fixture-registration-secret",reference_path="data.id",
    )
    good=ReferenceRegistrationKey.objects.create(
        source=source,endpoint=fixture[8],name="Own Registration",prefix="a"*16,
        key_hash="a"*64,last_four="aaaa",expires_at=timezone.now()+timedelta(days=1),
    )
    # Deliberate synthetic historical/corrupt row bypasses the current issue method.
    ReferenceRegistrationKey.objects.create(
        source=source,endpoint=fixture[9],name="Foreign Registration",prefix="b"*16,
        key_hash="b"*64,last_four="bbbb",expires_at=timezone.now()+timedelta(days=1),
    )
    for version in ("v1","v2"):
        result=fixture[4].get(path(fixture,"registration-keys/",version))
        assert result.status_code==200,result.data
        assert [row["id"] for row in result.json()["keys"]]==[str(good.pk)]
        assert str(fixture[9].pk) not in str(result.json())
