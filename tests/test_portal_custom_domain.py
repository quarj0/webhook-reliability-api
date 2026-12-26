"""Isolated custom-domain portal tests: no actual DNS, Cloudflare or payment calls."""

import json
import shutil
import subprocess
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

import httpx
import pytest
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from apps.billing.models import WorkspaceEnterpriseContract
from apps.controlplane.models import AccountMembership, ProjectSubscription
from apps.customer_portal.domain_authority import domain_authority
from apps.customer_portal.domain_edge import signature
from apps.customer_portal.domain_lifecycle import (
    STATE,
    domain_ready,
    mark_deleting,
    reconcile_one,
)
from apps.customer_portal.domain_models import (
    PortalDomain,
    PortalDomainBudget,
    PortalDomainHostingEntitlement,
    PortalDomainSession,
)
from apps.customer_portal.domain_provider import (
    CloudflareProvider,
    Hostname,
    ProviderError,
    public_subdomain,
)
from apps.webhooks.models import Account, Project
from tests import test_customer_portal_api as portal_fixtures

HOST = "hooks.customer-example.com"
TARGET = "portal.hookstride.com"
KEY = "a5" * 32
ZONE = "b" * 32


class FakeCloudflare:
    zone_id = ZONE

    def __init__(self):
        self.rows = {}
        self.created = 0
        self.deleted = 0
        self.unknown = False
        self.pending_certificate = False
        self.external_count = 0

    def quota_used(self):
        return len(self.rows) + self.external_count

    def find(self, hostname):
        return self.rows.get(hostname)

    def get(self, provider_id, hostname):
        row = self.rows.get(hostname)
        if row is not None and row.id != provider_id:
            raise ProviderError("Identity mismatch")
        return row

    def create(self, hostname):
        self.created += 1
        row = Hostname(
            str(uuid4()),
            hostname,
            "active",
            "pending_validation" if self.pending_certificate else "active",
        )
        self.rows[hostname] = row
        if self.unknown:
            raise ProviderError("Request outcome unknown")
        return row

    def delete(self, provider_id):
        self.deleted += 1
        for hostname, row in list(self.rows.items()):
            if provider_id == row.id:
                del self.rows[hostname]


@override_settings(
    DASHBOARD_OPTIONAL_MFA=True,
    HOOKSTRIDE_PORTAL_DOMAIN_TARGET=TARGET,
    HOOKSTRIDE_PORTAL_EDGE_HMAC_KEY=KEY,
)
class DomainTests(TestCase):
    issue = portal_fixtures.PortalTests.issue

    def setUp(self):
        # DRF throttles use a process-wide cache; Django rollback does not
        # reset cache keys when synthetic users and IPs are reused.
        cache.clear()
        self.addCleanup(cache.clear)
        portal_fixtures.PortalTests.setUp(self)
        PortalDomainBudget.objects.get_or_create(pk=1)
        self.provider = FakeCloudflare()
        self.domain_url = self.base + "portal/domain/"
        self.paid.plan_code = "team"
        self.paid.current_period_end = timezone.now() + timedelta(days=30)
        self.paid.save(update_fields=["plan_code", "current_period_end"])

    def request_domain(self, hostname=HOST, **kwargs):
        return self.merchant.post(self.domain_url, {"hostname": hostname, **kwargs}, format="json")

    def claim(self, hostname=HOST):
        reply = self.request_domain(hostname)
        self.assertEqual(reply.status_code, 201, reply.data)
        return PortalDomain.objects.get(pk=reply.data["domain"]["id"])

    def reconcile(self, row, *, proof=True, cap=100):
        reconcile_one(row.pk, self.provider, cap, proof_check=lambda *args: proof)
        row.refresh_from_db()
        return row

    def activate(self):
        row = self.claim()
        self.reconcile(row)
        self.assertEqual(row.state, STATE.PROVISIONING)
        self.reconcile(row)
        self.assertTrue(domain_ready(row))
        return row

    def domain_session(self, hostname=HOST, scopes=None):
        origin = "https://" + hostname
        reply = self.merchant.post(
            self.base + "portal-sessions/",
            {"binding_id": self.binding, "origin": origin, "scopes": scopes or ["events:read"]},
            format="json",
        )
        self.assertEqual(reply.status_code, 201, reply.data)
        return reply.data["token"]

    def signed_get(self, raw, hostname=HOST, path="/control/v2/portal/session/", **overrides):
        bearer = "Bearer " + raw
        timestamp = str(int(timezone.now().timestamp()))
        signed = signature(bytes.fromhex(KEY), hostname, "GET", path, timestamp, bearer, b"")
        headers = {
            "HTTP_ORIGIN": "https://" + hostname,
            "HTTP_AUTHORIZATION": bearer,
            "HTTP_X_HOOKSTRIDE_PORTAL_HOST": hostname,
            "HTTP_X_HOOKSTRIDE_PORTAL_TIME": timestamp,
            "HTTP_X_HOOKSTRIDE_PORTAL_SIGNATURE": signed,
            **overrides,
        }
        return APIClient().get(path, secure=True, **headers)

    def test_invalid_hostname_does_not_disclose_validator_exception(self):
        with patch(
            "apps.customer_portal.domain_views.public_subdomain",
            side_effect=ValueError("Synthetic internal hostname validation secret"),
        ):
            denied = self.request_domain()
        self.assertEqual(denied.status_code, 400)
        self.assertNotIn(b"Synthetic internal hostname validation secret", denied.content)
        self.assertIn(b"eligible customer-owned public subdomain", denied.content)
        self.assertFalse(PortalDomain.objects.filter(workspace=self.account).exists())
        self.assertEqual(self.provider.created, 0)

    def test_team_included_normalization_limits_and_owner_authority(self):
        row = self.claim(HOST.upper())
        self.assertEqual(row.hostname, HOST)
        self.assertEqual(self.request_domain().status_code, 200)
        self.assertEqual(self.request_domain("webhooks.another-example.com").status_code, 409)
        self.assertEqual(self.request_domain(HOST, provider_id="x").status_code, 400)
        self.member.role = AccountMembership.Role.ADMIN
        self.member.save(update_fields=["role"])
        self.assertEqual(self.merchant.delete(self.domain_url).status_code, 403)
        self.assertEqual(self.request_domain().status_code, 403)
        self.assertEqual(self.provider.created, 0)

    def test_free_and_flex_without_addon_denied_then_actual_flex_period(self):
        self.paid.plan_code = "flex"
        self.paid.current_period_end = None
        self.paid.save(update_fields=["plan_code", "current_period_end"])
        self.assertEqual(self.request_domain().status_code, 403)
        now = timezone.now()
        addon = PortalDomainHostingEntitlement.objects.create(
            workspace=self.account,
            reference="fixture-paid-hosting",
            approved_at=now,
            valid_from=now,
            valid_until=now + timedelta(days=365),
        )
        row = self.activate()
        self.assertEqual(row.addon_id, addon.pk)
        addon.revoked_at = timezone.now()
        addon.save(update_fields=["revoked_at"])
        self.assertFalse(domain_ready(row))
        self.reconcile(row)
        self.assertEqual(row.state, STATE.RETIRED)
        self.paid.status = "cancelled"
        self.paid.save(update_fields=["status"])
        self.assertEqual(self.request_domain().status_code, 403)

    def test_flex_hosting_grant_cannot_be_extended_or_unrevoked(self):
        from django.db import IntegrityError, transaction

        now = timezone.now()
        grant = PortalDomainHostingEntitlement.objects.create(
            workspace=self.account,
            reference="immutable-hosting-period",
            valid_from=now - timedelta(days=1),
            valid_until=now + timedelta(days=365),
            approved_at=now - timedelta(days=1),
        )
        with self.assertRaises(IntegrityError), transaction.atomic():
            PortalDomainHostingEntitlement.objects.filter(pk=grant.pk).update(
                valid_until=now + timedelta(days=730)
            )
        PortalDomainHostingEntitlement.objects.filter(pk=grant.pk).update(revoked_at=now)
        with self.assertRaises(IntegrityError), transaction.atomic():
            PortalDomainHostingEntitlement.objects.filter(pk=grant.pk).update(revoked_at=None)

    def test_approved_custom_included_without_fabricated_team_or_flex(self):
        self.paid.status = "cancelled"
        self.paid.save(update_fields=["status"])
        from tests.enterprise_fixtures import enterprise_contract

        contract = enterprise_contract(self.account)
        row = self.activate()
        self.assertEqual(row.authority_id, contract.pk)
        contract.status = WorkspaceEnterpriseContract.Status.REVOKED
        contract.save(update_fields=["status"])
        self.assertFalse(domain_ready(row))
        self.reconcile(row)
        self.assertEqual(row.state, STATE.RETIRED)

    def test_proof_and_certificate_both_required_and_no_remote_adoption(self):
        row = self.claim()
        self.reconcile(row, proof=False)
        self.assertEqual(self.provider.created, 0)
        self.provider.pending_certificate = True
        self.reconcile(row)
        self.reconcile(row)
        self.assertFalse(domain_ready(row))
        self.provider.rows[HOST] = Hostname(row.provider_id, HOST, "active", "active")
        self.reconcile(row)
        self.assertTrue(domain_ready(row))
        self.reconcile(row, proof=None)
        self.assertFalse(domain_ready(row))
        self.assertEqual(self.provider.deleted, 0)
        self.reconcile(row)
        self.assertTrue(domain_ready(row))
        self.reconcile(row, proof=False)
        self.assertEqual(row.state, STATE.RETIRED)
        self.assertEqual(self.provider.deleted, 1)

    def test_uncertain_create_is_recovered_without_second_post_or_double_billing(self):
        row = self.claim()
        self.provider.unknown = True
        self.reconcile(row)
        self.assertEqual(self.provider.created, 1)
        self.assertTrue(row.create_intent_at)
        self.assertEqual(row.provider_id, "")
        self.reconcile(row)
        self.assertEqual(self.provider.created, 1)
        self.assertTrue(domain_ready(row))

    def test_preexisting_remote_identity_is_never_adopted_or_deleted(self):
        row = self.claim()
        self.provider.rows[HOST] = Hostname(str(uuid4()), HOST, "active", "active")
        self.reconcile(row)
        self.assertEqual(row.last_result, "hostname_unavailable")
        self.assertIsNone(row.create_intent_at)
        self.assertEqual(self.provider.created, 0)
        row_id = row.pk
        self.assertEqual(self.merchant.delete(self.domain_url).status_code, 204)
        reconcile_one(row_id, self.provider, proof_check=lambda *args: True)
        self.assertFalse(PortalDomain.objects.filter(pk=row_id).exists())
        self.assertEqual(self.provider.deleted, 0)

    def test_remote_cap_pending_and_unverified_claim_does_not_block_real_owner(self):
        first = Account.objects.create(name="Another", slug="another-domain")
        project = Project.objects.create(account=first, name="Another", slug="another")
        ProjectSubscription.objects.create(
            project=project,
            provider="direct",
            plan_code="team",
            status="active",
            current_period_end=timezone.now() + timedelta(days=30),
        )
        from apps.customer_portal.domain_lifecycle import request_claim

        pending = request_claim(first.pk, HOST, domain_authority(first.pk), TARGET)
        row = self.claim()
        self.assertNotEqual(pending.dns_challenge, row.dns_challenge)
        self.provider.external_count = 100
        self.reconcile(row)
        self.assertEqual(row.last_result, "capacity_wait")
        self.assertEqual(self.provider.created, 0)
        self.provider.external_count = 99
        self.reconcile(row)
        self.reconcile(row)
        self.assertTrue(domain_ready(row))
        self.reconcile(pending)
        self.assertEqual(self.provider.created, 1)
        self.assertFalse(domain_ready(pending))

    def test_attested_domain_session_scope_and_bearer_cannot_be_reused_directly(self):
        row = self.activate()
        raw = self.domain_session()
        self.assertTrue(PortalDomainSession.objects.filter(domain=row).exists())
        self.assertEqual(self.signed_get(raw).status_code, 200)
        no_edge = APIClient().get(
            self.portal + "session/",
            secure=True,
            HTTP_AUTHORIZATION="Bearer " + raw,
            HTTP_ORIGIN="https://" + HOST,
        )
        self.assertEqual(no_edge.status_code, 401)
        self.assertEqual(
            self.signed_get(raw, hostname="hooks.foreign-example.com").status_code, 401
        )
        self.assertEqual(
            self.signed_get(raw, HTTP_X_HOOKSTRIDE_PORTAL_SIGNATURE="0" * 64).status_code,
            401,
        )
        # A signed request must never reach a project/dashboard path.
        self.assertEqual(self.signed_get(raw, path=self.base + "portal/config/").status_code, 404)
        row.ready_until = timezone.now() - timedelta(seconds=1)
        row.save(update_fields=["ready_until"])
        self.assertEqual(self.signed_get(raw).status_code, 401)

    def test_actual_worker_signature_roundtrip_against_live_drf_request_pipeline(self):
        if not shutil.which("node"):
            self.skipTest("Node is required to execute the dedicated edge contract.")
        row = self.activate()
        raw = self.domain_session(scopes=["events:read", "subscriptions:write"])
        project_root = Path(__file__).resolve().parent.parent

        def worker_headers(path, method="GET", body="", hostname=HOST):
            script = """
                import { handlePortalRequest } from "./deploy/customer-portal-edge/worker.mjs";
                import { readFileSync } from "node:fs";
                const fixture = JSON.parse(readFileSync(0, "utf8"));
                const origin = "https://" + fixture.hostname;
                const request = new Request(origin + fixture.path, {
                    method: fixture.method,
                    headers: {
                        Authorization: "Bearer " + fixture.token,
                        Origin: origin,
                        "Content-Type": "application/json",
                        Host: "foreign.example.com",
                        "X-Hookstride-Portal-Signature": "spoofed",
                    },
                    ...(fixture.method === "GET" ? {} : { body: fixture.body }),
                });
                const reply = await handlePortalRequest(request, {
                    PORTAL_EDGE_HMAC_KEY: fixture.key,
                    PORTAL_API_ORIGIN: "https://api-dev.hookstride.com",
                }, async (url, init) => {
                    console.log(JSON.stringify({
                        path: new URL(url).pathname + new URL(url).search,
                        headers: Object.fromEntries(init.headers.entries()),
                        body: init.body ? Buffer.from(init.body).toString() : "",
                    }));
                    return new Response("{}");
                });
                if (reply.status !== 200) process.exit(2);
            """
            child = subprocess.run(
                ["node", "--input-type=module", "--eval", script],
                input=json.dumps(
                    {
                        "hostname": hostname,
                        "path": path,
                        "method": method,
                        "token": raw,
                        "key": KEY,
                        "body": body,
                    }
                ),
                cwd=project_root,
                capture_output=True,
                text=True,
                check=True,
                timeout=10,
            )
            result = json.loads(child.stdout)
            self.assertEqual(result["path"], path)
            self.assertEqual(result["body"], body)
            self.assertNotIn("host", result["headers"])
            return {
                "HTTP_" + name.upper().replace("-", "_"): value
                for name, value in result["headers"].items()
                if name != "content-type"
            }

        client = APIClient()
        session_path = self.portal + "session/"
        headers = worker_headers(session_path)
        self.assertEqual(client.get(session_path, secure=True, **headers).status_code, 200)
        self.assertEqual(
            client.get(
                session_path,
                secure=True,
                HTTP_ORIGIN=headers["HTTP_ORIGIN"],
                HTTP_AUTHORIZATION=headers["HTTP_AUTHORIZATION"],
                HTTP_HOST=HOST,
            ).status_code,
            400,
        )
        self.assertEqual(
            client.get(
                session_path,
                secure=True,
                HTTP_ORIGIN=headers["HTTP_ORIGIN"],
                HTTP_AUTHORIZATION=headers["HTTP_AUTHORIZATION"],
            ).status_code,
            401,
        )
        foreign_headers = worker_headers(session_path, hostname="hooks.foreign-example.com")
        self.assertEqual(client.get(session_path, secure=True, **foreign_headers).status_code, 401)
        subscriptions = self.portal + "subscriptions/"
        body = '{"event_types":["invoice.paid"]}'
        write_headers = worker_headers(subscriptions, "PUT", body)
        self.assertEqual(
            client.put(
                subscriptions, body, content_type="application/json", secure=True, **write_headers
            ).status_code,
            200,
        )
        self.assertEqual(
            client.put(
                subscriptions,
                '{"event_types":[]}',
                content_type="application/json",
                secure=True,
                **write_headers,
            ).status_code,
            401,
        )
        foreign = Account.objects.create(name="Foreign", slug="foreign-portal")
        foreign_project = Project.objects.create(account=foreign, name="Foreign", slug="foreign")
        from apps.webhooks.models import Endpoint, Event

        endpoint = Endpoint.objects.create(
            project=foreign_project, name="Foreign", url="https://example.net/hooks"
        )
        event = Event.objects.create(endpoint=endpoint, event_type="invoice.paid", payload={})
        event_path = self.portal + f"events/{event.pk}/"
        self.assertEqual(
            client.get(event_path, secure=True, **worker_headers(event_path)).status_code, 404
        )
        row.ready_until = timezone.now() - timedelta(seconds=1)
        row.save(update_fields=["ready_until"])
        self.assertEqual(
            client.get(session_path, secure=True, **worker_headers(session_path)).status_code, 401
        )
        self.reconcile(row)
        self.paid.status = "cancelled"
        self.paid.save(update_fields=["status"])
        self.assertEqual(
            client.get(session_path, secure=True, **worker_headers(session_path)).status_code, 401
        )

    def test_downgrade_repurchase_and_retired_hostname_cannot_resurrect_session(self):
        row = self.activate()
        raw = self.domain_session()
        self.paid.status = "cancelled"
        self.paid.save(update_fields=["status"])
        self.assertEqual(self.signed_get(raw).status_code, 401)
        self.paid.status = "active"
        self.paid.save(update_fields=["status"])
        self.assertEqual(self.signed_get(raw).status_code, 401)
        self.reconcile(row)
        self.assertEqual(row.state, STATE.RETIRED)
        new = self.activate()
        self.assertNotEqual(new.pk, row.pk)
        self.assertEqual(self.signed_get(raw).status_code, 401)
        self.assertEqual(self.signed_get(self.domain_session()).status_code, 200)

    def test_account_deletion_and_removal_keep_provider_reservation_until_verified(self):
        row = self.activate()
        from apps.controlplane.account_erasure import purge_django

        purge_django(self.actor, [self.account.pk], [self.project.pk])
        row.refresh_from_db()
        self.assertIsNone(row.workspace_id)
        self.assertFalse(domain_ready(row))
        self.reconcile(row)
        self.assertEqual(row.state, STATE.RETIRED)
        self.assertEqual(self.provider.deleted, 1)
        self.assertIsNone(row.authority_id)
        self.assertEqual(row.dns_challenge, "")

    def test_uncertain_absence_does_not_release_reservation(self):
        row = self.claim()
        with patch.object(self.provider, "create", side_effect=ProviderError("unknown")):
            self.reconcile(row)
        mark_deleting(row)
        self.reconcile(row)
        self.assertEqual(row.state, STATE.DELETING)
        self.assertTrue(row.create_intent_at)
        self.assertEqual(row.last_result, "create_unconfirmed")

    def test_custom_domain_provider_configuration_does_not_mutate_without_approval(self):
        with override_settings(HOOKSTRIDE_PORTAL_DOMAIN_TARGET=""):
            self.assertEqual(self.request_domain().status_code, 503)
            self.assertFalse(PortalDomain.objects.exists())

    def test_continuously_renewed_team_retains_domain_authority(self):
        row = self.activate()
        self.paid.current_period_end += timedelta(days=30)
        self.paid.save(update_fields=["current_period_end"])
        self.assertTrue(domain_ready(row))


def test_public_suffix_validation_never_writes_cache_or_fetches_dns():
    from apps.customer_portal import domain_provider

    # Independent from a user's warmed cache or a writable container home.
    with patch.object(domain_provider._EXTRACT._cache, "get", side_effect=KeyError):
        assert public_subdomain("portal.customer-example.com") == "portal.customer-example.com"
        with pytest.raises(ValueError):
            public_subdomain("customer-example.com")
    assert not domain_provider._EXTRACT._cache.enabled
    assert domain_provider._EXTRACT.suffix_list_urls == ()


@pytest.mark.parametrize(
    "hostname",
    [
        "example.com",
        "*.example.com",
        "127.0.0.1",
        "portal.hookstride.com",
        "example.com:443",
        "https://hooks.example.com",
        "x.y.internal",
        "x.y.workers.dev",
        "x.github.io",
        "a..example.com",
        "a.example.com.",
    ],
)
def test_hostname_rejects_invalid_or_shared_suffix(hostname):
    with pytest.raises(ValueError):
        public_subdomain(hostname)


def test_cloudflare_transport_pins_zone_and_verifies_dual_status():
    calls = []
    provider_id = str(uuid4())

    def transport(request):
        calls.append(request)
        assert request.url.host == "api.cloudflare.com"
        assert "/zones/" + ZONE + "/custom_hostnames" in request.url.path
        if request.url.path.endswith("/quota"):
            body = {"success": True, "result": {"used": 99}}
        elif request.method == "POST":
            body = {
                "success": True,
                "result": {
                    "id": provider_id,
                    "hostname": HOST,
                    "status": "active",
                    "ssl": {"status": "pending_validation"},
                },
            }
        elif request.method == "GET":
            body = {"success": True, "result": [], "result_info": {"total_count": 0}}
        else:
            body = {"success": True, "result": {"id": provider_id}}
        return httpx.Response(200, json=body)

    provider = CloudflareProvider(ZONE, "synthetic-token", transport=httpx.MockTransport(transport))
    assert provider.quota_used() == 99
    assert provider.find(HOST) is None
    assert not provider.create(HOST).ready
    provider.delete(provider_id)
    assert len(calls) == 4
    provider.close()


@pytest.mark.django_db(transaction=True)
def test_concurrent_paid_claims_reserve_global_provider_budget_once():
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    from django.db import close_old_connections, connection, connections

    if connection.vendor != "postgresql":
        pytest.skip("Requires PostgreSQL row-level locks.")
    PortalDomainBudget.objects.get_or_create(pk=1)
    from apps.customer_portal.domain_lifecycle import request_claim

    now = timezone.now()
    ids = []
    for number in range(2):
        account = Account.objects.create(name=f"Merchant {number}", slug=f"merchant-race-{number}")
        project = Project.objects.create(account=account, name="Project", slug="project")
        ProjectSubscription.objects.create(
            project=project,
            provider="direct",
            plan_code="team",
            status="active",
            current_period_end=now + timedelta(days=30),
        )
        ids.append(
            request_claim(
                account.pk,
                f"hooks{number}.merchant-example.com",
                domain_authority(account.pk),
                TARGET,
            ).pk
        )
    provider = FakeCloudflare()
    start = Barrier(2)

    def run(claim_id):
        close_old_connections()
        try:
            start.wait(timeout=5)
            reconcile_one(claim_id, provider, cap=1, proof_check=lambda *args: True)
        finally:
            connections.close_all()

    with (
        override_settings(
            HOOKSTRIDE_PORTAL_DOMAIN_TARGET=TARGET,
            HOOKSTRIDE_PORTAL_EDGE_HMAC_KEY=KEY,
        ),
        ThreadPoolExecutor(max_workers=2) as workers,
    ):
        jobs = [workers.submit(run, claim_id) for claim_id in ids]
        for job in jobs:
            job.result(timeout=15)
    assert provider.created == 1
    assert PortalDomain.objects.filter(create_intent_at__isnull=False).count() == 1
    assert PortalDomain.objects.filter(last_result="capacity_wait").count() == 1
