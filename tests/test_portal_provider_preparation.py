"""Isolated source-only provider contracts; no live DNS, provider or secrets."""

import asyncio
import json
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import timedelta
from threading import Barrier
from time import monotonic
from unittest import skipUnless
from unittest.mock import MagicMock, patch
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

import dns.message
import dns.name
import dns.rdataclass
import dns.rdatatype
import dns.resolver
import dns.rrset
import httpx
import pytest
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.db import close_old_connections, connection
from django.test import TestCase, TransactionTestCase
from django.utils import timezone
from rest_framework.response import Response
from rest_framework.test import APIRequestFactory

from apps.controlplane.base import ControlPlaneAuthenticatedView
from apps.controlplane.models import AccountMembership, ControlToken, ProjectSubscription, UserMFA
from apps.destinations.models import (
    PortalBrand,
    PortalDomainConnectAttempt,
    PortalHostedDomainClaim,
)
from apps.destinations.portal_provider_contract import (
    DomainConnectContract,
    HostObservation,
    ProviderContractError,
    SaaSContract,
    custom_hostname_create_body,
    discovery_urls,
    exact_cname_observed,
    hosted_evidence_current,
    parse_custom_hostname,
    read_custom_hostname,
    signed_ownership_apply_url,
    verify_discovery,
)
from apps.destinations.portal_provider_scope import (
    check_hosted_claim,
    prepare_domain_connect,
    reserve_hosted_claim,
    verify_domain_connect_return,
)
from apps.webhooks.models import Account, Project
from tests.project_fixtures import grant_test_team

HOST = "hooks.merchant.example.com"
ZONE = "example.com"
SAAS = SaaSContract(
    "a" * 32, "fixture-portal.example.net", "customer.fixture-portal.example.net", uuid4()
)
DC = DomainConnectContract(
    "https://discovery.cloudflare.com",
    "https://api.cloudflare.com/domainconnect",
    "https://dash.cloudflare.com/domainconnect",
    "fixture-cloudflare",
    "https://dashboard.example.net",
    "_fixturekey",
    uuid4(),
    1,
)
DISCOVERY = "discovery.cloudflare.com"
PROVIDER_SETTINGS = {
    "providerId": DC.provider_id,
    "urlAPI": DC.api_base,
    "urlSyncUX": DC.apply_base,
}


def provider_reply(
    provider_id, *, hostname=HOST, hostname_status="pending", cert_status="pending_validation"
):
    return {
        "success": True,
        "errors": [],
        "result": {
            "id": str(provider_id),
            "hostname": hostname,
            "status": hostname_status,
            "ownership_verification": {
                "type": "txt",
                "name": "_cf-custom-hostname." + hostname,
                "value": "fixture-ownership-proof",
            },
            "ssl": {
                "type": "dv",
                "method": "txt",
                "wildcard": False,
                "status": cert_status,
                "hosts": [hostname],
                "validation_records": [
                    {"txt_name": "_acme-challenge." + hostname, "txt_value": "fixture-dcv-proof"},
                ],
            },
        },
    }


def test_cloudflare_provider_contract_exact_records_and_fixed_read_request():
    provider_id = uuid4()
    requests = []

    def fake(request):
        requests.append(request)
        return httpx.Response(
            200, stream=httpx.ByteStream(json.dumps(provider_reply(provider_id)).encode())
        )

    async def read():
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(fake), trust_env=False
        ) as client:
            return await read_custom_hostname(client, SAAS, hostname=HOST, provider_id=provider_id)

    snapshot = asyncio.run(read())
    assert len(requests) == 1
    assert requests[0].method == "GET"
    assert str(requests[0].url) == (
        f"https://api.cloudflare.com/client/v4/zones/{SAAS.zone_id}/custom_hostnames/{provider_id}"
    )
    assert [tuple((record.type, record.name, record.value)) for record in snapshot.records] == [
        ("TXT", "_cf-custom-hostname." + HOST, "fixture-ownership-proof"),
        ("TXT", "_acme-challenge." + HOST, "fixture-dcv-proof"),
        ("CNAME", HOST, SAAS.cname_target),
    ]
    assert not snapshot.provider_active
    assert custom_hostname_create_body(SAAS, HOST) == {
        "hostname": HOST,
        "ssl": {
            "type": "dv",
            "method": "txt",
            "wildcard": False,
            "settings": {"min_tls_version": "1.2"},
        },
    }


@pytest.mark.parametrize(
    "bad",
    [
        "redirect",
        "oversize",
        "compression",
        "foreign",
        "wrong-id",
        "wrong-proof",
        "conflicting-proof",
        "wildcard",
        "custom-origin",
        "foreign-cert-host",
        "duplicate-json",
        "nonfinite-json",
    ],
)
def test_provider_data_cannot_redirect_or_adopt_unrelated_records(bad):
    provider_id = uuid4()
    data = provider_reply(provider_id)
    calls = []

    def fake(request):
        calls.append(request.url)
        if bad == "redirect":
            return httpx.Response(302, headers={"Location": "https://outside.example.com"})
        if bad == "duplicate-json":
            return httpx.Response(200, stream=httpx.ByteStream(b'{"success":false,"success":true}'))
        if bad == "nonfinite-json":
            return httpx.Response(200, stream=httpx.ByteStream(b'{"success":true,"result":NaN}'))
        if bad == "oversize":
            return httpx.Response(200, stream=httpx.ByteStream(b"x" * 65537))
        if bad == "compression":
            return httpx.Response(
                200, headers={"Content-Encoding": "gzip"}, stream=httpx.ByteStream(b"x")
            )
        if bad == "foreign":
            data["result"]["hostname"] = "foreign.example.com"
        elif bad == "wrong-id":
            data["result"]["id"] = str(uuid4())
        elif bad == "wrong-proof":
            data["result"]["ownership_verification"]["name"] = (
                "_cf-custom-hostname.foreign.example.com"
            )
        elif bad == "conflicting-proof":
            data["result"]["ssl"]["validation_records"][0]["txt_record"] = "different"
        elif bad == "wildcard":
            data["result"]["ssl"]["wildcard"] = True
        elif bad == "custom-origin":
            data["result"]["custom_origin_server"] = "foreign.example.com"
        elif bad == "foreign-cert-host":
            data["result"]["ssl"]["hosts"] = ["foreign.example.com"]
        return httpx.Response(200, stream=httpx.ByteStream(json.dumps(data).encode()))

    async def read():
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(fake), follow_redirects=True
        ) as client:
            await read_custom_hostname(client, SAAS, hostname=HOST, provider_id=provider_id)

    with pytest.raises(ProviderContractError):
        asyncio.run(read())
    assert len(calls) == 1


@pytest.mark.parametrize("delay", ["headers", "body"])
def test_provider_read_cancels_slow_headers_or_drip_fed_body(delay):
    # Actual asyncio cancellation, no network, no clock mock. A drip feed
    # stays below HTTPX's per-operation timeout but exceeds the total limit.
    closed = []

    class SlowStream(httpx.AsyncByteStream):
        async def __aiter__(self):
            while True:
                await asyncio.sleep(0.01)
                yield b"x"

        async def aclose(self):
            closed.append(True)

    async def fake(_request):
        if delay == "headers":
            try:
                await asyncio.sleep(3)
            finally:
                closed.append(True)
        return httpx.Response(200, stream=SlowStream())

    async def read():
        async with httpx.AsyncClient(transport=httpx.MockTransport(fake)) as client:
            await read_custom_hostname(client, SAAS, hostname=HOST, provider_id=uuid4())

    started = monotonic()
    with (
        patch("apps.destinations.portal_provider_contract.PROVIDER_DEADLINE_SECONDS", 0.1),
        pytest.raises(ProviderContractError, match="Provider response unavailable"),
    ):
        asyncio.run(read())
    assert monotonic() - started < 2
    assert closed == [True]


def test_exact_dns_cname_requires_direct_bound_target_without_alias_or_ip_inference():
    qname = dns.name.from_text(HOST + ".")
    target = dns.name.from_text(SAAS.cname_target + ".")
    other = dns.name.from_text("outside.example.net.")
    resolver = MagicMock()

    def answer(records, question=qname):
        wire = dns.message.make_response(dns.message.make_query(question, "CNAME"))
        wire.answer.extend(records)
        return dns.resolver.Answer(
            question,
            dns.rdatatype.CNAME,
            dns.rdataclass.IN,
            wire,
        )

    direct = dns.rrset.from_text(qname, 60, "IN", "CNAME", target.to_text())
    resolver.resolve.return_value = answer([direct])
    assert exact_cname_observed(SAAS, HOST, resolver=resolver)
    resolver.resolve.assert_called_once_with(
        qname,
        "CNAME",
        search=False,
        lifetime=3,
        raise_on_no_answer=False,
    )
    resolver.resolve.return_value = answer(
        [
            dns.rrset.from_text(qname, 60, "IN", "CNAME", other.to_text()),
        ]
    )
    assert not exact_cname_observed(SAAS, HOST, resolver=resolver)
    resolver.resolve.return_value = answer(
        [
            dns.rrset.from_text(qname, 60, "IN", "CNAME", other.to_text()),
            dns.rrset.from_text(other, 60, "IN", "CNAME", target.to_text()),
        ]
    )
    assert not exact_cname_observed(SAAS, HOST, resolver=resolver)
    resolver.resolve.return_value = answer([direct], question=other)
    assert not exact_cname_observed(SAAS, HOST, resolver=resolver)
    resolver.resolve.return_value = answer(
        [
            dns.rrset.from_text(qname, 60, "IN", "A", "192.0.2.1"),
        ]
    )
    assert not exact_cname_observed(SAAS, HOST, resolver=resolver)


def test_provider_active_alone_not_ready_and_fresh_exact_host_evidence():
    provider_id, generation, workspace = uuid4(), uuid4(), uuid4()
    now = timezone.now()
    data = provider_reply(provider_id, hostname_status="active", cert_status="active")
    snapshot = parse_custom_hostname(
        SAAS, data, hostname=HOST, provider_id=provider_id, observed_at=now
    )
    observation = HostObservation(
        hostname=HOST,
        cname_target=SAAS.cname_target,
        tls_hostname=HOST,
        tls_verified=True,
        portal_route_verified=True,
        route_workspace=str(workspace),
        route_revision=generation,
        observed_at=now,
    )
    args = dict(
        contract=SAAS,
        hostname=HOST,
        provider_id=provider_id,
        workspace=workspace,
        revision=generation,
        now=now,
    )
    assert hosted_evidence_current(snapshot=snapshot, observation=observation, **args)
    for invalid in (
        replace(observation, cname_target="outside.example.net"),
        replace(observation, tls_hostname="foreign.example.net"),
        replace(observation, tls_verified=False),
        replace(observation, portal_route_verified=False),
        replace(observation, route_workspace=str(uuid4())),
        replace(observation, route_revision=uuid4()),
        replace(observation, observed_at=now - timedelta(minutes=3)),
        replace(observation, observed_at=now + timedelta(seconds=1)),
    ):
        assert not hosted_evidence_current(snapshot=snapshot, observation=invalid, **args)
    for invalid in (
        replace(snapshot, certificate_status="pending_validation"),
        replace(snapshot, hostname_status="test_active"),
        replace(snapshot, zone_id="b" * 32),
        replace(snapshot, provider_revision=uuid4()),
        replace(snapshot, observed_at=now - timedelta(minutes=3)),
    ):
        assert not hosted_evidence_current(snapshot=invalid, observation=observation, **args)


def test_no_main_zone_or_arbitrary_origin_and_exact_domain_connect_signature_bytes():
    with pytest.raises(ProviderContractError):
        SaaSContract("a" * 32, "hookstride.com", "portal.hookstride.com", uuid4())
    for value in (
        "http://dash.cloudflare.com",
        "https://dash.cloudflare.com.evil.example",
        "https://dash.cloudflare.com@evil.example",
        "https://dash.cloudflare.com/a/../b",
        "https://dash.cloudflare.com:8443",
        "https://dash.cloudflare.com/a?query=1",
    ):
        with pytest.raises(ProviderContractError):
            replace(DC, apply_base=value)
    settings_url, template_url = discovery_urls(
        DC,
        hostname=HOST,
        zone=ZONE,
        discovery_txt=DISCOVERY,
    )
    assert settings_url == DC.discovery_base + "/v2/example.com/settings"
    assert template_url.endswith("/providers/hookstride.com/services/portal-ownership")
    for txt, settings, version in (
        ("127.0.0.1", PROVIDER_SETTINGS, 1),
        (DISCOVERY, {**PROVIDER_SETTINGS, "urlAPI": "https://outside.example.com"}, 1),
        (DISCOVERY, {**PROVIDER_SETTINGS, "urlSyncUX": "https://outside.example.com"}, 1),
        (DISCOVERY, {**PROVIDER_SETTINGS, "providerId": "outside"}, 1),
        (DISCOVERY, PROVIDER_SETTINGS, 2),
    ):
        with pytest.raises(ProviderContractError):
            verify_discovery(
                DC,
                hostname=HOST,
                zone=ZONE,
                discovery_txt=txt,
                settings=settings,
                template_version=version,
            )
    verify_discovery(
        DC,
        hostname=HOST,
        zone=ZONE,
        discovery_txt=DISCOVERY,
        settings=PROVIDER_SETTINGS,
        template_version=1,
    )
    signed = []

    def signer(data):
        signed.append(data)
        return b"\xff" * 256

    nonce = "a" * 43
    challenge = uuid4()
    url = signed_ownership_apply_url(
        DC, hostname=HOST, zone=ZONE, challenge=challenge, nonce=nonce, signer=signer
    )
    parsed = urlsplit(url)
    query = parse_qs(parsed.query)
    assert query["host"] == ["hooks.merchant"]
    assert query["domain"] == ["example.com"]
    assert query["challenge"] == [str(challenge)]
    assert query["redirect_uri"] == [DC.dashboard_origin + "/portal-domain-return?nonce=" + nonce]
    assert "state" not in query
    assert list(query)[-2:] == ["key", "sig"]
    assert signed == [parsed.query.split("&key=", 1)[0].encode("ascii")]


class FixtureProviderView(ControlPlaneAuthenticatedView):
    """Test-only authenticated entrypoint, deliberately absent from URLConf."""

    def post(self, request, project_id):
        action = request.data["action"]
        if action == "reserve":
            return Response({"revision": reserve_hosted_claim(request, project_id, SAAS).revision})
        if action == "start":
            return Response(
                {
                    "url": prepare_domain_connect(
                        request,
                        project_id,
                        DC,
                        zone=ZONE,
                        discovery_txt=DISCOVERY,
                        provider_settings=PROVIDER_SETTINGS,
                        template_version=1,
                        signer=lambda _: b"x" * 256,
                    )
                }
            )
        if action == "finish":
            return Response(
                {
                    "expires": verify_domain_connect_return(
                        request,
                        project_id,
                        DC,
                        nonce=request.data["nonce"],
                    )
                }
            )
        raise AssertionError("Unexpected fixture action")


def owner_fixture(name, *, hostname=HOST):
    user = get_user_model().objects.create_user(username=name)
    UserMFA.objects.create(user=user, confirmed_at=timezone.now())
    account = Account.objects.create(name=name, slug=name)
    member = AccountMembership.objects.create(user=user, account=account, role="owner")
    project = Project.objects.create(account=account, name=name, slug=name)
    grant_test_team(account, project)
    token, raw = ControlToken.issue(
        user=user,
        name="Dashboard session",
        mfa_verified=True,
        expires_at=timezone.now() + timedelta(minutes=30),
    )
    brand = PortalBrand.objects.create(
        workspace=account,
        name=name,
        accent="#123456",
        logo="",
        hostname=hostname,
        verified_until=timezone.now() + timedelta(days=1),
    )
    return project, member, brand, token, raw


def request_fixture(project, raw, action, **kwargs):
    request = APIRequestFactory().post(
        "/fixture/", {"action": action, **kwargs}, format="json", HTTP_AUTHORIZATION="Bearer " + raw
    )
    return FixtureProviderView.as_view()(request, project_id=project.pk)


def nonce_from(response):
    return parse_qs(
        urlsplit(parse_qs(urlsplit(response.data["url"]).query)["redirect_uri"][0]).query
    )["nonce"][0]


class PortalProviderScopeTests(TestCase):
    def setUp(self):
        cache.clear()
        self.project, self.member, self.brand, self.token, self.raw = owner_fixture("merchant")

    @patch("apps.destinations.portal.verified", return_value=True)
    def test_only_current_owner_can_reserve_exact_host_and_foreign_claim_not_disclosed(
        self, verify
    ):
        first = request_fixture(self.project, self.raw, "reserve")
        assert first.status_code == 200, first.data
        assert request_fixture(self.project, self.raw, "reserve").data == first.data
        other, _, _, _, raw = owner_fixture("other")
        assert request_fixture(other, self.raw, "reserve").status_code == 404
        denied = request_fixture(other, raw, "reserve")
        assert denied.status_code == 400
        assert "merchant" not in str(denied.data)
        assert PortalHostedDomainClaim.objects.count() == 1
        self.member.role = "admin"
        self.member.save()
        assert request_fixture(self.project, self.raw, "reserve").status_code == 403
        verify.assert_called()

    @patch("apps.destinations.portal.verified", return_value=True)
    def test_plan_revoked_after_dns_and_host_change_never_reserves(self, verify):
        def downgrade(*_):
            ProjectSubscription.objects.filter(project=self.project).update(plan_code="flex")
            return True

        verify.side_effect = downgrade
        assert request_fixture(self.project, self.raw, "reserve").status_code == 403
        assert not PortalHostedDomainClaim.objects.exists()
        ProjectSubscription.objects.filter(project=self.project).update(plan_code="team")

        def update(*_):
            PortalBrand.objects.filter(pk=self.brand.pk).update(
                hostname="new.example.com", challenge=uuid4()
            )
            return True

        verify.side_effect = update
        assert request_fixture(self.project, self.raw, "reserve").status_code == 400
        assert not PortalHostedDomainClaim.objects.exists()

    @patch("apps.destinations.portal.verified", return_value=True)
    def test_readiness_requires_current_claim_provider_binding_and_dns(self, verify):
        assert request_fixture(self.project, self.raw, "reserve").status_code == 200
        claim = PortalHostedDomainClaim.objects.get()
        provider_id = uuid4()
        now = timezone.now()
        snapshot = parse_custom_hostname(
            SAAS,
            provider_reply(provider_id, hostname_status="active", cert_status="active"),
            hostname=HOST,
            provider_id=provider_id,
            observed_at=now,
        )
        observation = HostObservation(
            hostname=HOST,
            cname_target=SAAS.cname_target,
            tls_hostname=HOST,
            tls_verified=True,
            portal_route_verified=True,
            route_workspace=str(self.project.account_id),
            route_revision=claim.revision,
            observed_at=now,
        )

        class FixtureReadinessView(ControlPlaneAuthenticatedView):
            def get(inner, request, project_id):
                return Response(
                    {
                        "ready": check_hosted_claim(
                            request,
                            project_id,
                            SAAS,
                            snapshot=snapshot,
                            observation=observation,
                        )
                    }
                )

        def current():
            request = APIRequestFactory().get("/fixture/", HTTP_AUTHORIZATION="Bearer " + self.raw)
            return FixtureReadinessView.as_view()(request, project_id=self.project.pk)

        assert current().data == {"ready": False}
        # Simulated bound provider ID from future, reviewed provisioning step.
        PortalHostedDomainClaim.objects.update(provider_hostname_id=provider_id)
        assert current().data == {"ready": True}
        verify.return_value = False
        assert current().data == {"ready": False}
        verify.return_value = True
        PortalBrand.objects.update(challenge=uuid4())
        assert current().data == {"ready": False}
        PortalBrand.objects.update(challenge=self.brand.challenge)
        ProjectSubscription.objects.filter(project=self.project).update(plan_code="flex")
        assert current().status_code == 403

    @skipUnless(connection.vendor == "postgresql", "requires real PostgreSQL")
    @patch("apps.destinations.portal.verified", return_value=True)
    def test_provider_records_default_deny_nonowner_even_with_accidental_table_grants(
        self, _verify
    ):
        assert request_fixture(self.project, self.raw, "reserve").status_code == 200
        assert request_fixture(self.project, self.raw, "start").status_code == 200
        second, _, _, _, raw = owner_fixture("foreign", hostname="foreign.example.com")
        assert request_fixture(second, raw, "reserve").status_code == 200
        assert request_fixture(second, raw, "start").status_code == 200
        with connection.cursor() as cursor:
            cursor.execute("CREATE ROLE portal_fixture_nonowner NOLOGIN NOBYPASSRLS")
            # Static SQL table names only; a future operator role must not
            # gain implicit access even if relation privileges are granted.
            cursor.execute("""
                GRANT SELECT, UPDATE, DELETE ON
                    destinations_portalhosteddomainclaim,
                    destinations_portaldomainconnectattempt
                TO portal_fixture_nonowner
                """)
            cursor.execute("""
                SELECT relrowsecurity FROM pg_class WHERE oid IN
                    ('destinations_portalhosteddomainclaim'::regclass,
                     'destinations_portaldomainconnectattempt'::regclass)
                """)
            assert cursor.fetchall() == [(True,), (True,)]
            cursor.execute("SET LOCAL ROLE portal_fixture_nonowner")
            try:
                cursor.execute("SELECT count(*) FROM destinations_portalhosteddomainclaim")
                assert cursor.fetchone() == (0,)
                cursor.execute("SELECT count(*) FROM destinations_portaldomainconnectattempt")
                assert cursor.fetchone() == (0,)
                cursor.execute("UPDATE destinations_portalhosteddomainclaim SET hostname=hostname")
                assert cursor.rowcount == 0
                cursor.execute(
                    "UPDATE destinations_portaldomainconnectattempt SET hostname=hostname"
                )
                assert cursor.rowcount == 0
                cursor.execute("DELETE FROM destinations_portalhosteddomainclaim")
                assert cursor.rowcount == 0
                cursor.execute("DELETE FROM destinations_portaldomainconnectattempt")
                assert cursor.rowcount == 0
            finally:
                cursor.execute("RESET ROLE")
        assert PortalHostedDomainClaim.objects.count() == 2
        assert PortalDomainConnectAttempt.objects.count() == 2

    @patch("apps.destinations.portal.verified")
    def test_callback_nonce_exact_session_one_time_and_independent_dns(self, verify):
        PortalBrand.objects.filter(pk=self.brand.pk).update(verified_until=None)
        started = request_fixture(self.project, self.raw, "start")
        assert started.status_code == 200, started.data
        nonce = nonce_from(started)
        attempt = PortalDomainConnectAttempt.objects.get()
        assert nonce != attempt.nonce_digest
        assert attempt.project_id == self.project.pk and attempt.issuer_id == self.token.pk
        assert attempt.expires_at <= timezone.now() + timedelta(minutes=10)
        _, raw2 = ControlToken.issue(
            user=self.token.user,
            name="Dashboard session",
            mfa_verified=True,
            expires_at=timezone.now() + timedelta(minutes=30),
        )
        assert request_fixture(self.project, raw2, "finish", nonce=nonce).status_code == 404
        other = Project.objects.create(account=self.project.account, name="Second", slug="second")
        assert request_fixture(other, self.raw, "finish", nonce=nonce).status_code == 404
        with patch(__name__ + ".DC", replace(DC, revision=uuid4())):
            assert request_fixture(self.project, self.raw, "finish", nonce=nonce).status_code == 404
        verify.return_value = False
        assert request_fixture(self.project, self.raw, "finish", nonce=nonce).status_code == 400
        assert PortalBrand.objects.get().verified_until is None
        verify.return_value = True
        finished = request_fixture(self.project, self.raw, "finish", nonce=nonce)
        assert finished.status_code == 200, finished.data
        assert PortalBrand.objects.get().verified_until is not None
        assert PortalDomainConnectAttempt.objects.get().consumed_at is not None
        assert request_fixture(self.project, self.raw, "finish", nonce=nonce).status_code == 404

    @patch("apps.destinations.portal.verified", return_value=True)
    def test_callback_rejects_expired_or_replaced_challenge(self, verify):
        response = request_fixture(self.project, self.raw, "start")
        nonce = nonce_from(response)
        PortalDomainConnectAttempt.objects.update(expires_at=timezone.now())
        assert request_fixture(self.project, self.raw, "finish", nonce=nonce).status_code == 404
        verify.assert_not_called()
        nonce = nonce_from(request_fixture(self.project, self.raw, "start"))
        PortalBrand.objects.update(challenge=uuid4(), verified_until=None)
        assert request_fixture(self.project, self.raw, "finish", nonce=nonce).status_code == 404
        verify.assert_not_called()

    @patch("apps.destinations.portal.verified")
    def test_callback_revalidates_revoked_role_after_dns(self, verify):
        PortalBrand.objects.update(verified_until=None)
        nonce = nonce_from(request_fixture(self.project, self.raw, "start"))

        def revoke(*_):
            AccountMembership.objects.filter(pk=self.member.pk).update(role="viewer")
            return True

        verify.side_effect = revoke
        assert request_fixture(self.project, self.raw, "finish", nonce=nonce).status_code == 403
        assert PortalBrand.objects.get().verified_until is None
        assert PortalDomainConnectAttempt.objects.get().consumed_at is None


@skipUnless(connection.vendor == "postgresql", "requires real PostgreSQL")
class PortalProviderConcurrencyTests(TransactionTestCase):
    def test_concurrent_callback_consumes_exact_nonce_only_once(self):
        cache.clear()
        project, _, brand, _, raw = owner_fixture("callback-race")
        PortalBrand.objects.filter(pk=brand.pk).update(verified_until=None)
        nonce = nonce_from(request_fixture(project, raw, "start"))
        barrier = Barrier(2)

        def dns(*_):
            barrier.wait(timeout=10)
            return True

        def execute():
            close_old_connections()
            try:
                return request_fixture(project, raw, "finish", nonce=nonce).status_code
            finally:
                close_old_connections()

        with (
            patch("apps.destinations.portal.verified", side_effect=dns),
            ThreadPoolExecutor(max_workers=2) as pool,
        ):
            one, two = pool.submit(execute), pool.submit(execute)
            assert sorted([one.result(timeout=15), two.result(timeout=15)]) == [200, 404]
        assert PortalDomainConnectAttempt.objects.get().consumed_at is not None
        assert PortalBrand.objects.get().verified_until is not None

    def test_concurrent_claims_one_global_hostname_winner(self):
        cache.clear()
        first, _, _, _, raw1 = owner_fixture("first")
        second, _, _, _, raw2 = owner_fixture("second")
        barrier = Barrier(2)

        def dns(*_):
            barrier.wait(timeout=10)
            return True

        def execute(project, raw):
            close_old_connections()
            try:
                return request_fixture(project, raw, "reserve").status_code
            finally:
                close_old_connections()

        with (
            patch("apps.destinations.portal.verified", side_effect=dns),
            ThreadPoolExecutor(max_workers=2) as pool,
        ):
            one = pool.submit(execute, first, raw1)
            two = pool.submit(execute, second, raw2)
            assert sorted([one.result(timeout=15), two.result(timeout=15)]) == [200, 400]
        assert PortalHostedDomainClaim.objects.count() == 1
