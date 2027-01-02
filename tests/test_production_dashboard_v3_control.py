"""Actual Django/PG tenant, entitlement and allowance boundary for private V3."""
import asyncio
import hashlib
from datetime import timedelta
from time import monotonic
from uuid import uuid4

import httpx
import pytest
from asgiref.sync import sync_to_async
from django.contrib.auth import get_user_model
from django.db import connection
from django.utils import timezone
from rest_framework.test import APIClient

from apps.billing.models import WorkspaceGoAllocation
from apps.controlplane.models import (
    AccountMembership,
    ControlToken,
    ProjectSubscription,
    ProjectSubscriptionSecurityEpoch,
)
from apps.events import go_history
from apps.webhooks.models import Account, Endpoint, Project, UsageMonthly
from apps.webhooks.usage import current_period_start

pytestmark = pytest.mark.django_db(transaction=True)


@pytest.fixture
def scope(settings):
    settings.GO_DASHBOARD_ORIGIN = "https://fixture.invalid"
    settings.GO_DASHBOARD_READ_TOKEN = "whdr_" + "ab"*32
    account = Account.objects.create(name="Private receipt fixture", slug="private-v3")
    user = get_user_model().objects.create_user(username="private-v3")
    member = AccountMembership.objects.create(account=account, user=user, role="developer")
    project = Project.objects.create(
        account=account, name="Owned", slug="owned", django_admission_epoch=uuid4(),
    )
    foreign_account = Account.objects.create(name="Foreign", slug="foreign-private-v3")
    foreign = Project.objects.create(account=foreign_account, name="Foreign", slug="foreign")
    endpoint = Endpoint.objects.create(
        project=project, name="Receiver", url="https://fixture.invalid/receiver",
    )
    token, raw = ControlToken.issue(
        user=user, name="Dashboard session", expires_at=timezone.now()+timedelta(minutes=20),
        login_method=ControlToken.LoginMethod.EMAIL_CODE,
    )
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION="Bearer " + raw)
    return account, project, foreign, endpoint, member, token, client


def route(scope, suffix):
    return f"/control/v2/projects/{scope[1].pk}/{suffix}"


def transport(monkeypatch, scope, function, *, analytics=False):
    calls = []
    def response(request):
        calls.append(request.url.path)
        assert request.url.host == "fixture.invalid"
        assert request.headers.get_list("X-Hookstride-Project") == [str(scope[1].pk)]
        assert request.headers["Authorization"].startswith("Bearer whdr_")
        return function(request)
    real_client = httpx.AsyncClient

    async def async_response(request):
        assert request.headers["Accept-Encoding"] == "identity"
        value = await sync_to_async(response, thread_sensitive=True)(request)
        return httpx.Response(value.status_code, headers=value.headers,
                              stream=httpx.ByteStream(value.content))

    def make_client(**kwargs):
        return real_client(transport=httpx.MockTransport(async_response), **kwargs)

    monkeypatch.setattr(go_history.httpx, "AsyncClient", make_client)
    try:
        yield calls
    finally:
        monkeypatch.setattr(go_history.httpx, "AsyncClient", real_client)


def reply(value, status=200, *, marker=True):
    headers = {"X-Hookstride-Data-Plane":"go"}
    if marker:
        headers["X-Hookstride-Private-History-V2"] = "1"
    return httpx.Response(status, headers=headers, json=value)


def queue_payload(scope):
    endpoint = scope[3]
    return {"queue":"dead-letter","count":1,"next":None,"previous":None,"results":[{
        "id":str(uuid4()),"endpoint":str(endpoint.pk),"replayed_from":None,
        "event_type":"fixture.event","status":"failed","attempt_count":2,
        "next_attempt_at":None,"created_at":timezone.now().isoformat(),"delivered_at":None,
        "last_http_status":401,"last_error":"receiver_http","transport":"http",
        "payload":{"internal":"never-forward"},
    }]}


def test_go_actionable_queue_exact_canonical_scope_and_no_legacy_fallback(scope,monkeypatch):
    client = scope[-1]
    body = queue_payload(scope)
    gen = transport(monkeypatch,scope,lambda request:reply(body))
    calls = next(gen)
    try:
        response = client.get(route(scope,"events/?queue=dead-letter"))
        assert response.status_code == 200
        data = response.json()
        assert data["queue"] == "dead-letter" and data["count"] == 1
        assert data["results"][0]["transport"] == "http"
        assert data["results"][0]["last_http_status"] == 401
        assert "payload" not in data["results"][0]
        assert calls == ["/internal/v2/history/events/dead-letter/"]
        assert response["Cache-Control"] == "private, no-store"
        assert client.get(route(scope,"events/?queue=dead-letter&status=failed")).status_code == 400
        assert len(calls) == 1
        foreign_path = f"/control/v2/projects/{scope[2].pk}/events/?queue=dead-letter"
        assert client.get(foreign_path).status_code == 404
        assert len(calls) == 1
    finally:
        gen.close()
    gen = transport(monkeypatch,scope,lambda request:reply({},404,marker=False))
    calls = next(gen)
    try:
        assert client.get(route(scope,"events/?queue=dead-letter")).status_code == 503
        assert calls == ["/internal/v2/history/events/dead-letter/"]
    finally:
        gen.close()


def test_go_actionable_queue_refuses_late_committed_membership_revocation(scope,monkeypatch):
    def revoked(request):
        AccountMembership.objects.filter(pk=scope[4].pk).update(is_active=False)
        return reply(queue_payload(scope))
    gen = transport(monkeypatch,scope,revoked)
    next(gen)
    try:
        response = scope[-1].get(route(scope,"events/?queue=dead-letter"))
        assert response.status_code in (403,404)
        assert "results" not in response.json()
    finally:
        gen.close()


def test_go_v3_metrics_exact_queue_and_legacy_plan_gate(scope,monkeypatch):
    now = timezone.now().isoformat()
    body = {"project":str(scope[1].pk),"window":{},"events":{"failed":90},"attempts":{},
            "queue":{"retrying":0,"failed":1},"notes":{},
            "trend":{"interval":"day","buckets":[{"start":now,"total":90,"failed":90,
                                                  "delivered":0,"pending":0}]}}
    gen = transport(monkeypatch,scope,lambda request:reply(body))
    calls = next(gen)
    try:
        path = route(scope,"delivery-metrics/?days=7")
        response = scope[-1].get(path)
        assert response.status_code == 200
        assert response.json()["events"]["failed"] == 90
        assert response.json()["queue"]["failed"] == 1
        assert calls == ["/internal/v2/history/delivery-metrics/"]
        assert scope[-1].get(route(scope,"delivery-metrics/?days=30")).status_code == 403
        assert len(calls) == 1
    finally:
        gen.close()
    subscription = ProjectSubscription.objects.create(
        project=scope[1], plan_code="team", status="active", provider="direct",
        current_period_end=timezone.now()+timedelta(days=1),
    )
    if connection.vendor != "postgresql":
        ProjectSubscriptionSecurityEpoch.objects.get_or_create(
            subscription=subscription, defaults={"epoch":uuid4()},
        )

    def revoke(request):
        ProjectSubscription.objects.filter(pk=subscription.pk).update(
            current_period_end=timezone.now()-timedelta(seconds=1),
        )
        return reply(body)

    gen = transport(monkeypatch,scope,revoke)
    calls = next(gen)
    try:
        response = scope[-1].get(route(scope,"delivery-metrics/?days=30"))
        assert response.status_code in (403,503)
        assert "events" not in response.json()
        assert calls == ["/internal/v2/history/delivery-metrics/"]
    finally:
        gen.close()


def empty_analytics(project):
    end = timezone.now().replace(microsecond=0)
    start = end-timedelta(hours=1)
    metric = {
        "events":{"accepted":0,"delivered":0,"failed":0,"pending":0,"recovered_after_retry":0},
        "attempts":{"total":0,"retried":0,"with_http_status":0},
        "latency":{k:{"samples":0,"p50":None,"p95":None,"p99":None}
                   for k in ("end_to_end_ms","dispatch_ms","receiver_ms")},
        "http_status":[],"failures":[],
    }
    return {"project":str(project.pk),"environment":"production","window":"1h",
            "captured_at":end.isoformat(),
            "current":{"start":start.isoformat(),"end":end.isoformat(),**metric},
            "previous":{"start":(start-timedelta(hours=1)).isoformat(),
                        "end":start.isoformat(),**metric},
            "destinations":[],"sources":[],
            "retry_trend":[{"start":start.isoformat(),"attempts":0,"retries":0}],
            "coverage":{"retention_days":90,"current_complete_by_retention":True,
                        "previous_complete_by_retention":True,"requested_start":start.isoformat(),
                        "source_unattributed_events":0,"destination_groups":0,
                        "source_groups":0,"resource_limit":100}}


def test_team_analytics_rechecks_authority_after_private_read(scope,monkeypatch,settings):
    settings.WEBHOOK_TEAM_LOG_RETENTION_DAYS = 90
    path = route(scope,"advanced-analytics/?window=1h")
    assert scope[-1].get(path).status_code == 403
    subscription = ProjectSubscription.objects.create(
        project=scope[1],plan_code="team",status="active",provider="direct",
        current_period_end=timezone.now()+timedelta(days=1),
    )
    if connection.vendor == 'postgresql':
        assert ProjectSubscriptionSecurityEpoch.objects.filter(subscription=subscription).exists()
    else:
        ProjectSubscriptionSecurityEpoch.objects.get_or_create(
            subscription=subscription, defaults={'epoch':uuid4()},
        )
    body = empty_analytics(scope[1])
    gen = transport(monkeypatch,scope,lambda request:reply(body),analytics=True)
    calls = next(gen)
    try:
        response = scope[-1].get(path)
        assert response.status_code == 200, response.data
        assert response.json()["coverage"]["retention_days"] == 90
        assert calls == ["/internal/v2/history/advanced-analytics/"]
    finally:
        gen.close()
    def revoke(request):
        ProjectSubscription.objects.filter(pk=subscription.pk).update(
            current_period_end=timezone.now()-timedelta(seconds=1),
        )
        return reply(body)
    gen = transport(monkeypatch,scope,revoke,analytics=True)
    next(gen)
    try:
        response = scope[-1].get(path)
        assert response.status_code in (403,503)
        assert "current" not in response.json()
    finally:
        gen.close()


def test_allowance_receipt_is_display_only_and_never_creates_source_usage(scope,monkeypatch):
    project=scope[1]
    now=timezone.now()
    period=current_period_start()
    allocation=WorkspaceGoAllocation.objects.create(
        workspace=scope[0],epoch=1,target_id=uuid4(),month=period,source="free",
        expires_at=now+timedelta(days=1),units=1000,project_ids=[str(project.pk)],
        observed_consumed=2,usage_observed_at=now-timedelta(seconds=20),
    )
    row=UsageMonthly.objects.create(project=project,period_start=period,go_events_ingested=2)
    def body(request):
        scope_hash = hashlib.sha256(str(project.pk).encode()).hexdigest()
        assert request.url.params["scope_hash"] == scope_hash
        return reply({"project":str(project.pk),"workspace":str(scope[0].pk),
            "allocation":str(allocation.pk),"target":str(allocation.target_id),
            "handoff":str(project.django_admission_epoch),"epoch":1,"allocated":1000,
            "consumed":5,"month":period.isoformat(),"expires_at":allocation.expires_at.isoformat(),
            "observed_at":timezone.now().isoformat(),"scope_hash":scope_hash})
    gen=transport(monkeypatch,scope,body)
    calls=next(gen)
    try:
        baseline = scope[-1].get(route(scope, "usage/")).json()["allowance"]
        assert baseline["workspace_allowance_observation_version"] == 1
        assert baseline["workspace_allowance_live"] is None
        assert baseline["workspace_allowance_calendar_used"] == 2
        assert baseline["workspace_flex_credits_remaining"] is None
        assert not calls
        response=scope[-1].get(route(scope,"allowance/"))
        assert response.status_code==200,response.data
        data=response.json()["allowance"]
        assert data["workspace_allowance_live"] is True, calls
        assert data["workspace_allowance_calendar_used"]==5
        assert data["workspace_go_events_reconciled"]==2
        assert calls==["/internal/v2/history/workspace-allowance/"]
        row.refresh_from_db()
        allocation.refresh_from_db()
        assert row.go_events_ingested==2 and allocation.observed_consumed==2
        assert UsageMonthly.objects.count()==1 and WorkspaceGoAllocation.objects.count()==1
    finally:
        gen.close()
    gen=transport(monkeypatch,scope,lambda request:reply({},404,marker=False))
    calls=next(gen)
    try:
        response=scope[-1].get(route(scope,"allowance/"))
        assert response.status_code==200
        assert response.json()["allowance"]["workspace_allowance_live"] is False
        assert calls==["/internal/v2/history/workspace-allowance/"]
    finally:
        gen.close()


def test_private_read_has_total_deadline_and_closes_trickle(scope, monkeypatch):
    real_client = httpx.AsyncClient
    closed = []

    class Trickle(httpx.AsyncByteStream):
        async def __aiter__(self):
            for _ in range(100):
                await asyncio.sleep(0.01)
                yield b" "

        async def aclose(self):
            closed.append(True)

    async def response(request):
        return httpx.Response(200, headers={
            "X-Hookstride-Data-Plane": "go",
            "X-Hookstride-Private-History-V2": "1",
        }, stream=Trickle())

    def make_client(**kwargs):
        return real_client(transport=httpx.MockTransport(response), **kwargs)

    monkeypatch.setattr(go_history.httpx, "AsyncClient", make_client)
    for path in ("delivery-metrics/", "workspace-allowance/"):
        started = monotonic()
        with pytest.raises(go_history.GoHistoryUnavailable):
            go_history.bounded_private_json(scope[1], path, {}, timeout=0.06, cap=4096)
        assert monotonic() - started < 0.5
    assert closed == [True, True]

    async def compressed(request):
        return httpx.Response(200, headers={
            "X-Hookstride-Data-Plane": "go",
            "X-Hookstride-Private-History-V2": "1",
            "Content-Encoding": "gzip",
        }, stream=Trickle())

    monkeypatch.setattr(go_history.httpx, "AsyncClient", lambda **kwargs:
                        real_client(transport=httpx.MockTransport(compressed), **kwargs))
    with pytest.raises(go_history.GoHistoryUnavailable):
        go_history.bounded_private_json(scope[1], "delivery-metrics/", {}, timeout=1, cap=4096)
    assert closed == [True, True, True]

    async def oversized(request):
        return httpx.Response(200, headers={
            "X-Hookstride-Data-Plane": "go",
            "X-Hookstride-Private-History-V2": "1",
        }, stream=httpx.ByteStream(b"x" * 4097))

    monkeypatch.setattr(go_history.httpx, "AsyncClient", lambda **kwargs:
                        real_client(transport=httpx.MockTransport(oversized), **kwargs))
    with pytest.raises(go_history.GoHistoryUnavailable):
        go_history.bounded_private_json(scope[1], "workspace-allowance/", {}, timeout=1, cap=4096)


    async def deeply_nested(request):
        return httpx.Response(200, headers={
            "X-Hookstride-Data-Plane": "go",
            "X-Hookstride-Private-History-V2": "1",
        }, stream=httpx.ByteStream(b"[" * 1500 + b"0" + b"]" * 1500))

    monkeypatch.setattr(go_history.httpx, "AsyncClient", lambda **kwargs:
                        real_client(transport=httpx.MockTransport(deeply_nested), **kwargs))
    with pytest.raises(go_history.GoHistoryUnavailable):
        go_history.bounded_private_json(scope[1], "workspace-allowance/", {}, timeout=1, cap=4096)
