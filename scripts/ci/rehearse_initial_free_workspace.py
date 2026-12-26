"""Hosted disposable PG18 + real Go HTTP first signup acceptance regression.

No external email/provider/network work. Guard the exact synthetic runner DB.
"""
import base64
import json
import os
import re
import secrets
import socket
import subprocess
import time
from datetime import timedelta
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import ProxyHandler, Request, build_opener

import psycopg
from django.db import connection
from django.test import override_settings
from django.utils import timezone
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo
from rest_framework.exceptions import ValidationError
from rest_framework.test import APIClient

from apps.billing.go_escrow import GoEscrowConflict, reserve_remaining_free
from apps.billing.models import WorkspaceGoAllocation
from apps.billing.renewal import reserve_checkout
from apps.controlplane.go_production_config import stage_commissioned_configuration
from apps.controlplane.go_production_initial_free import activate_initial_free
from apps.controlplane.go_production_refresh import refresh_commissioned_workspace
from apps.controlplane.models import AccountMembership, BillingRecord
from apps.security.passwordless import consume_code, issue_code, verified_user
from apps.webhooks.models import APIKey, Endpoint, Event, Project


def guard():
    if os.getenv("RUNNER_ENVIRONMENT")!="github-hosted" or os.getenv("GITHUB_ACTIONS")!="true":
        raise RuntimeError("Hosted disposable fixture only")
    with connection.cursor() as c:
        c.execute("SELECT current_database(),session_user")
        if c.fetchone()!=("hookstride_production_fixture","ci"):
            raise RuntimeError("Unexpected fixture database")
        c.execute("SELECT id FROM hookstride_data.workspace_escrow_authority WHERE singleton")
        target=c.fetchone()[0]
        c.execute("""INSERT INTO hookstride_data.compatible_delivery_logins(login_oid)
                     VALUES(to_regrole('hookstride_prod_go_worker')::oid) ON CONFLICT DO NOTHING""")
    return target


def role_dsn(role):
    password=secrets.token_hex(24)
    with connection.cursor() as c:
        c.execute(sql.SQL("ALTER ROLE {} PASSWORD {}").format(
            sql.Identifier(role),sql.Literal(password),
        ))
    info=conninfo_to_dict(os.environ["DATABASE_URL"])
    assert info["dbname"]=="hookstride_production_fixture"
    info.update(user=role,password=password,sslmode="disable")
    return make_conninfo(**info)


def signup(label):
    email=f"fixture-{label}-{secrets.token_hex(6)}@example.com"
    # Real passwordless signup and verified project provisioning, simulated
    # transport only; the raw OTP never leaves this test process.
    with patch("apps.security.passwordless._mail") as mail:
        challenge=issue_code(email=email,workspace_name="Disposable Signup")
        code=re.search(r"code is ([0-9]{8})\b",mail.call_args.args[2]).group(1)
    verified=consume_code(challenge_id=challenge.pk,code=code)
    user=verified_user(email=verified.email,workspace_name=verified.workspace_name)
    membership=AccountMembership.objects.get(user=user)
    assert membership.role=="owner" and membership.is_active
    project=Project.objects.get(account=membership.account)
    endpoint=Endpoint.objects.create(project=project,name="Synthetic destination",
                                    url="https://receiver.example.test/")
    _,raw_key=APIKey.issue(project=project,name="Synthetic API key")
    return project,endpoint,raw_key


def run():
    target_id=guard()
    publisher_dsn=role_dsn("hookstride_prod_go_publisher")
    api_dsn=role_dsn("hookstride_prod_go_api")
    stage_key=b"d"*32
    inbound_key=b"i"*32
    opener=build_opener(ProxyHandler({}))
    signing_keys=json.dumps({"k1":base64.b64encode(b"s"*32).decode()})
    with override_settings(CONTROL_DEFAULT_EVENT_QUOTA=1000,WEBHOOK_SIGNING_KEYS=signing_keys,
                           WEBHOOK_SIGNING_ACTIVE_KEY_ID="k1",GO_DASHBOARD_READ_TOKEN=""):
        project,endpoint,key=signup("new")
        # Fresh candidate production role must not permit legacy event history
        # before automatic initial authority, even through an existing v1 mount.
        with (
            patch.dict(os.environ,{"HOOKSTRIDE_GO_FLEET_WORKER_LOGIN":"hookstride_prod_go_worker"}),
            override_settings(ALLOWED_HOSTS=["testserver"],
                              HOOKSTRIDE_BILLING_RESERVATIONS_PAUSED=True),
        ):
            denied=APIClient().post(
                "/api/v1/events/",{"endpoint":str(endpoint.pk),"event_type":"fixture.legacy",
                                    "payload":{}},
                format="json",secure=True,HTTP_AUTHORIZATION="Bearer "+key,
            )
            assert denied.status_code==503 and "provisioning" in str(denied.data["detail"])
            assert not Event.objects.filter(endpoint__project=project).exists()
            user=AccountMembership.objects.get(account_id=project.account_id,role="owner").user
            try:
                reserve_checkout(project,user,reference="whr_synthetic_fresh",
                                 plan_code="flex",plan={})
            except ValidationError:
                pass
            else:
                raise AssertionError("Fresh paused billing made an actual checkout reservation")
            assert not BillingRecord.objects.filter(subscription__project=project).exists()
        foreign,foreign_endpoint,_=signup("historical")
        # Any historical legacy event blocks automatic initial ownership,
        # even if its monthly usage row is zero/missing.
        Event.objects.create(endpoint=foreign_endpoint,event_type="fixture.old",payload={})
        with socket.socket() as sock:
            sock.bind(("127.0.0.1",0))
            port=sock.getsockname()[1]
        env={**os.environ,
             "HOOKSTRIDE_DATA_PLANE_DATABASE_URL":api_dsn,
             "HOOKSTRIDE_DATA_PLANE_LISTEN_ADDR":f"127.0.0.1:{port}",
             "HOOKSTRIDE_GO_ALLOW_IDLE_WORKER":"1","HOOKSTRIDE_GO_PROJECT_ADMISSION":"1"}
        # Use the exact compiled Go binary with the actual restricted role on
        # disposable loopback HTTP; separate existing production image test
        # proves TLS and network binding under serve-production-ingress.
        with subprocess.Popen([os.environ["INITIAL_FREE_GO_BINARY"],"serve"],env=env,
                              stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL) as proc:
            try:
                def post(dest, receipt):
                    payload=json.dumps({"endpoint":str(dest),"event_type":"fixture.signup",
                                        "payload":{"a":1}}).encode()
                    req=Request(f"http://127.0.0.1:{port}/api/v2/events/",data=payload,method="POST",
                        headers={"Authorization":"Bearer "+key,"Idempotency-Key":receipt,
                                 "Content-Type":"application/json"})
                    try:
                        response=opener.open(req,timeout=5)
                    except HTTPError as exc:
                        response=exc
                    with response:
                        return response.status,json.load(response)
                for _ in range(100):
                    if proc.poll() is not None:
                        raise RuntimeError("Isolated Go fixture exited")
                    try:
                        with opener.open(f"http://127.0.0.1:{port}/api/v2/health/",timeout=1) as r:
                            assert r.status==200
                        break
                    except OSError:
                        time.sleep(.1)
                else:
                    raise RuntimeError("Isolated Go fixture not ready")
                assert post(endpoint.pk,"before")[0]==401
                context={"workspace_id":project.account_id,"expected_target_id":target_id,
                         "delivery_key":stage_key,"inbound_key":inbound_key}
                with psycopg.connect(publisher_dsn,autocommit=True) as publisher:
                    def prove_no_interim_intake(**kwargs):
                        assert post(endpoint.pk,"interim")[0]==401
                        return stage_commissioned_configuration(**kwargs)
                    with patch(
                        "apps.controlplane.go_production_refresh.stage_commissioned_configuration",
                        side_effect=prove_no_interim_intake,
                    ):
                        assert refresh_commissioned_workspace(publisher,**context)=="activated"
                    assert not activate_initial_free(publisher,workspace_id=foreign.account_id,
                                                    expected_target_id=target_id)
                    assert not WorkspaceGoAllocation.objects.filter(
                        workspace_id=foreign.account_id,
                    ).exists()
                    allocation=WorkspaceGoAllocation.objects.get(workspace_id=project.account_id)
                    project.refresh_from_db()
                    assert project.django_admission_epoch==allocation.pk
                    assert allocation.units==1000
                    first=post(endpoint.pk,"one")
                    duplicate=post(endpoint.pk,"one")
                    assert first[0]==201 and duplicate[0]==200
                    assert first[1]["id"]==duplicate[1]["id"]
                    assert post(foreign_endpoint.pk,"foreign")[0]==400
                    # Unknown-result retry of exact first publication, after
                    # actual intake, cannot replace a grant or consume again.
                    assert publisher.execute(
                        "SELECT hookstride_data.publish_initial_free_workspace(%s,%s,%s)",
                        (project.account_id,allocation.pk,target_id),
                    ).fetchone()==(project.pk,)
                    try:
                        publisher.execute("SELECT * FROM hookstride_data.events")
                    except psycopg.errors.InsufficientPrivilege:
                        pass
                    else:
                        raise AssertionError("Restricted publisher read event rows")
                    try:
                        publisher.execute(
                            "SELECT hookstride_data.publish_initial_free_workspace(%s,%s,%s)",
                            (foreign.account_id,allocation.pk,target_id),
                        )
                    except psycopg.errors.InsufficientPrivilege:
                        pass
                    else:
                        raise AssertionError("Foreign initial reservation accepted")
                    assert refresh_commissioned_workspace(publisher,**context)=="refreshed"
                    # An acknowledged target must never be compensated, even
                    # if a caller misses the publisher response.
                    with connection.cursor() as c:
                        c.execute(
                            "SELECT hookstride_data.release_unpublished_initial_free(%s,%s,%s)",
                            (project.account_id,allocation.pk,target_id),
                        )
                        assert c.fetchone()==(False,)
                    try:
                        publisher.execute(
                            "SELECT hookstride_data.release_unpublished_initial_free(%s,%s,%s)",
                            (project.account_id,allocation.pk,target_id),
                        )
                    except psycopg.errors.InsufficientPrivilege:
                        pass
                    else:
                        raise AssertionError("Publisher may not cancel source reservations")

                    # Deterministic eligibility race between committed source
                    # reservation and real restricted target publication.
                    raced,_,_=signup("owner-race")
                    def change_owner_after_reserve(**kwargs):
                        reserved=reserve_remaining_free(**kwargs)
                        AccountMembership.objects.filter(account_id=raced.account_id).update(
                            is_active=False,
                        )
                        return reserved
                    with patch(
                        "apps.controlplane.go_production_initial_free.reserve_remaining_free",
                        side_effect=change_owner_after_reserve,
                    ):
                        try:
                            activate_initial_free(publisher,workspace_id=raced.account_id,
                                                  expected_target_id=target_id)
                        except psycopg.errors.InsufficientPrivilege:
                            pass
                        else:
                            raise AssertionError("Revoked owner acquired initial authority")
                    assert not WorkspaceGoAllocation.objects.filter(
                        workspace_id=raced.account_id,
                    ).exists()
                    # Stale source-only reservation from the previous UTC
                    # month is released under exact no-target proof before a
                    # fresh first reservation. No epoch inflation/quota reset.
                    stale,_,_=signup("month-rollover")
                    old=reserve_remaining_free(workspace_id=stale.account_id,target_id=target_id)
                    prev=(timezone.now().date().replace(day=1)-timedelta(days=1)).replace(day=1)
                    WorkspaceGoAllocation.objects.filter(pk=old.pk).update(
                        month=prev,expires_at=timezone.now()-timedelta(days=1),
                    )
                    assert activate_initial_free(publisher,workspace_id=stale.account_id,
                                                 expected_target_id=target_id)
                    fresh=WorkspaceGoAllocation.objects.get(workspace_id=stale.account_id)
                    assert fresh.epoch==1 and fresh.month!=prev
                    # Quota reduction after a source-only reservation
                    # must not strand the original complete Free hold.
                    changed,_,_=signup("quota-reduced")
                    reserve_remaining_free(workspace_id=changed.account_id,target_id=target_id)
                    Project.objects.filter(pk=changed.pk).update(monthly_event_quota=500)
                    try:
                        activate_initial_free(publisher,workspace_id=changed.account_id,
                                              expected_target_id=target_id)
                    except GoEscrowConflict:
                        pass
                    else:
                        raise AssertionError("Stale reservation quota accepted")
                    assert not WorkspaceGoAllocation.objects.filter(
                        workspace_id=changed.account_id,
                    ).exists()
                    assert activate_initial_free(publisher,workspace_id=changed.account_id,
                                                 expected_target_id=target_id)
                    revised=WorkspaceGoAllocation.objects.get(workspace_id=changed.account_id)
                    assert revised.units==500
                    # Wrong target fails before any durable reservation.
                    wrong,_,_=signup("wrong-target")
                    try:
                        activate_initial_free(publisher,workspace_id=wrong.account_id,
                                              expected_target_id=foreign.pk)
                    except GoEscrowConflict:
                        pass
                    else:
                        raise AssertionError("Wrong target reserved Free credits")
                    assert not WorkspaceGoAllocation.objects.filter(
                        workspace_id=wrong.account_id,
                    ).exists()

                with connection.cursor() as c:
                    c.execute("SELECT consumed FROM hookstride_data.workspace_intake_grants "
                              "WHERE workspace_id=%s",(project.account_id,))
                    assert c.fetchone()==(1,)
                    c.execute("SELECT count(*) FROM hookstride_data.events WHERE project_id=%s",
                              (project.pk,))
                    assert c.fetchone()==(1,)
                    c.execute("SELECT count(*) FROM hookstride_data.delivery_outbox "
                              "WHERE scope_project=%s",(project.pk,))
                    assert c.fetchone()==(1,)
                print("PASS: verified signup, first Free authority, no interim key, "
                      "real v2 HTTP duplicate and scope")
            finally:
                proc.terminate()
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()
