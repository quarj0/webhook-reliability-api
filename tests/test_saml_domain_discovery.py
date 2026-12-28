"""Domain ownership routes only to a pinned IdP; it is never login proof."""

from datetime import timedelta
from types import SimpleNamespace

import dns.name
import pytest
from django.db import IntegrityError, transaction
from django.utils import timezone
from rest_framework.test import APIClient

from apps.security.models import (
    WorkspaceSAMLConfiguration,
    WorkspaceSAMLDomain,
    WorkspaceSAMLTransaction,
)
from apps.security.saml_domains import _proof_present, normalized_domain
from apps.security.saml_login import COOKIE
from tests.enterprise_fixtures import enterprise_contract
from tests.test_saml_workspace_login import configured  # noqa: F401

pytestmark = pytest.mark.django_db
DISCOVER = "/control/v2/auth/saml/discover/"


@pytest.mark.parametrize(
    "value",
    [
        "com",
        "co.uk",
        "github.io",
        "*.example.com",
        "foo@company.com",
        "127.0.0.1",
        "evil.com/path",
        "example.com.",
        "example.invalid",
        "公司。",
        "foo..com",
        "x.com:443",
        "a" * 64 + ".example.com",
        "a-" * 31 + "-.example.com",
        "-" + "a" * 62 + ".example.com",
        ("a" * 63 + ".") * 3 + "b" * 50 + ".com",
        "a-" * 100 + ".com/",
    ],
)
def test_reject_unsafe_domains(value):
    with pytest.raises(ValueError):
        normalized_domain(value)


def test_canonicalization():
    assert normalized_domain("EXAMPLE.COM") == "example.com"
    assert normalized_domain("Bücher.de") == normalized_domain("xn--bcher-kva.de")
    assert normalized_domain("example.github.io") == "example.github.io"
    hyphenated = ("a-" * 31 + "a") + ".example.com"
    assert normalized_domain(hyphenated) == hyphenated
    exact_proof_limit = ("a" * 63 + ".") * 3 + "b" * 41 + ".com"
    assert len("_hookstride-sso." + exact_proof_limit) == 253
    assert normalized_domain(exact_proof_limit) == exact_proof_limit


def test_dns_only_exact_txt(monkeypatch):
    qname = dns.name.from_text("_hookstride-sso.example.com.")

    def resolve(name, rdtype, **kw):
        assert name == qname and rdtype == "TXT" and kw == {"search": False, "lifetime": 3}
        return SimpleNamespace(
            canonical_name=qname, rrset=SimpleNamespace(name=qname), __iter__=lambda: iter([])
        )

    class Answer:
        canonical_name = qname
        rrset = SimpleNamespace(name=qname)

        def __iter__(self):
            return iter([SimpleNamespace(strings=[b"hookstride-", b"sso=abc"])])

    answer = Answer()

    def exact(name, kind, **kwargs):
        resolve(name, kind, **kwargs)
        return answer

    monkeypatch.setattr("dns.resolver.Resolver.resolve", lambda self, *a, **kw: exact(*a, **kw))
    assert _proof_present("example.com", "abc")
    assert not _proof_present("example.com", "other")
    answer.canonical_name = dns.name.from_text("unrelated.example.com.")
    assert not _proof_present("example.com", "abc")


def test_discovery_requires_verified_exact_domain(configured, monkeypatch):  # noqa: F811
    workspace, second, _, _, _, _, _, admin, _ = configured
    route = f"/control/v2/workspaces/{workspace.id}/saml/domain/"
    visitor = APIClient()
    denied = "https://frontend.example.invalid/login/saml?unavailable=1"
    assert visitor.get(DISCOVER, {"domain": "example.com"}, secure=True)["Location"] == denied
    assert visitor.get(route, secure=True).status_code == 401
    assert (
        admin.put(
            f"/control/v2/workspaces/{second.id}/saml/domain/",
            {"domain": "example.com"},
            format="json",
            secure=True,
        ).status_code
        == 403
    )
    pending = admin.put(route, {"domain": "EXAMPLE.COM"}, format="json", secure=True)
    assert pending.status_code == 200, pending.content
    assert pending.data["domain"] == "example.com" and pending.data["status"] == "pending"
    assert pending.data["txt_name"] == "_hookstride-sso.example.com"
    assert visitor.get(DISCOVER, {"domain": "example.com"}, secure=True)["Location"] == denied
    monkeypatch.setattr("apps.security.saml_domains._proof_present", lambda *a: False)
    assert admin.post(route, {}, format="json", secure=True).status_code == 400
    monkeypatch.setattr("apps.security.saml_domains._proof_present", lambda *a: True)
    confirmed = admin.post(route, {}, format="json", secure=True)
    assert confirmed.status_code == 200 and confirmed.data["status"] == "verified", (
        confirmed.content
    )
    assert not confirmed.data["txt_value"]
    assert visitor.get(DISCOVER, {"domain": "sub.example.com"}, secure=True)["Location"] == denied
    assert visitor.get(DISCOVER, {"domain": "owner@example.com"}, secure=True)["Location"] == denied
    start = visitor.get(DISCOVER, {"domain": "EXAMPLE.COM"}, secure=True)
    assert start.status_code == 302 and start["Location"].startswith(
        "https://idp.example.invalid/sso?"
    )
    assert start.cookies[COOKIE]["httponly"] and start.cookies[COOKIE]["secure"]
    assert WorkspaceSAMLTransaction.objects.get().configuration.account_id == workspace.id
    assert admin.delete(route, secure=True).status_code == 200
    assert visitor.get(DISCOVER, {"domain": "example.com"}, secure=True)["Location"] == denied


def test_expiry_and_global_uniqueness(configured, monkeypatch):  # noqa: F811
    workspace, second, _, _, _, _, _, admin, _ = configured
    config = WorkspaceSAMLConfiguration.objects.get(account=workspace)
    other = WorkspaceSAMLConfiguration.objects.create(account=second)
    route = f"/control/v2/workspaces/{workspace.id}/saml/domain/"
    assert (
        admin.put(route, {"domain": "example.com"}, format="json", secure=True).status_code == 200
    )
    monkeypatch.setattr("apps.security.saml_domains._proof_present", lambda *a: True)
    assert admin.post(route, {}, format="json", secure=True).status_code == 200
    claim = WorkspaceSAMLDomain.objects.get(configuration=config)
    now = timezone.now()
    with pytest.raises(IntegrityError), transaction.atomic():
        WorkspaceSAMLDomain.objects.create(
            configuration=other,
            configuration_revision=other.revision,
            domain=claim.domain,
            proof="other",
            proof_expires_at=now + timedelta(hours=1),
            verified_at=now,
            verified_until=now + timedelta(hours=1),
        )
    WorkspaceSAMLDomain.objects.filter(pk=claim.pk).update(
        verified_until=now - timedelta(seconds=1)
    )
    assert (
        APIClient()
        .get(DISCOVER, {"domain": "example.com"}, secure=True)["Location"]
        .endswith("/login/saml?unavailable=1")
    )


@pytest.mark.django_db(transaction=True)
def test_two_concurrent_verified_claims_only_one_wins(settings, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    from django.contrib.auth import get_user_model
    from django.core.cache import cache
    from django.db import connection, connections

    from apps.controlplane.base import _issue_control_token
    from apps.controlplane.models import AccountMembership, UserMFA
    from apps.webhooks.models import Account

    if connection.vendor != "postgresql":
        pytest.skip("Requires real PostgreSQL concurrent uniqueness enforcement")
    cache.clear()
    settings.HOOKSTRIDE_SAML_SP_ORIGIN = "https://api.example.invalid"
    settings.HOOKSTRIDE_FRONTEND_ORIGIN = "https://frontend.example.invalid"
    now = timezone.now()
    routes = []
    for index in range(2):
        u = get_user_model().objects.create_user(f"owner-{index}@example.invalid")
        account = Account.objects.create(name=f"owner {index}", slug=f"owner-{index}")
        AccountMembership.objects.create(user=u, account=account, role=AccountMembership.Role.OWNER)
        UserMFA.objects.create(user=u, encrypted_secret="fixture", confirmed_at=now)
        WorkspaceSAMLConfiguration.objects.create(
            account=account,
            enterprise_contract=enterprise_contract(
                account, now=now, expires_at=now + timedelta(hours=2)
            ),
            idp_entity_id="urn:example:idp",
            idp_sso_url="https://idp.example.invalid/sso",
            idp_signing_certificate="fixture",
            certificate_expires_at=now + timedelta(hours=2),
        )
        _, raw = _issue_control_token(u, mfa_verified=True)
        route = f"/control/v2/workspaces/{account.id}/saml/domain/"
        client = APIClient()
        client.credentials(HTTP_AUTHORIZATION=f"Bearer {raw}")
        assert (
            client.put(route, {"domain": "example.com"}, format="json", secure=True).status_code
            == 200
        )
        routes.append((route, raw))
    barrier = Barrier(2)

    def verified(*args):
        barrier.wait(timeout=10)
        return True

    monkeypatch.setattr("apps.security.saml_domains._proof_present", verified)

    def complete(item):
        route, raw = item
        try:
            client = APIClient()
            client.credentials(HTTP_AUTHORIZATION=f"Bearer {raw}")
            return client.post(route, {}, format="json", secure=True).status_code
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(complete, routes)) == [200, 400]
    assert (
        WorkspaceSAMLDomain.objects.filter(domain="example.com", verified_at__isnull=False).count()
        == 1
    )


def test_foreign_entitled_domain_is_not_readable_or_mutable(configured, monkeypatch):  # noqa: F811
    from django.contrib.auth import get_user_model

    from apps.controlplane.base import _issue_control_token
    from apps.controlplane.models import AccountMembership, UserMFA
    from apps.webhooks.models import Account

    workspace, _, _, _, _, _, _, manager, _ = configured
    owner = get_user_model().objects.create_user("foreign-owner@example.invalid")
    foreign = Account.objects.create(name="Foreign company", slug="foreign-company")
    AccountMembership.objects.create(user=owner, account=foreign, role=AccountMembership.Role.OWNER)
    UserMFA.objects.create(user=owner, encrypted_secret="fixture", confirmed_at=timezone.now())
    source = WorkspaceSAMLConfiguration.objects.get(account=workspace)
    other = WorkspaceSAMLConfiguration.objects.create(
        account=foreign,
        enterprise_contract=enterprise_contract(foreign),
        idp_entity_id=source.idp_entity_id,
        idp_sso_url=source.idp_sso_url,
        idp_signing_certificate=source.idp_signing_certificate,
        certificate_expires_at=source.certificate_expires_at,
    )
    _, raw = _issue_control_token(owner, mfa_verified=True)
    foreign_client = APIClient()
    foreign_client.credentials(HTTP_AUTHORIZATION=f"Bearer {raw}")
    route = f"/control/v2/workspaces/{foreign.id}/saml/domain/"
    result = foreign_client.put(route, {"domain": "example.com"}, format="json", secure=True)
    assert result.status_code == 200, result.content
    claim = WorkspaceSAMLDomain.objects.get(configuration=other)
    proof = claim.proof
    # Foreign owner is genuinely entitled and has a valid pending claim. The
    # original owner has no membership here, even though both have local MFA.
    assert manager.get(route, secure=True).status_code == 404
    assert (
        manager.put(route, {"domain": "another.com"}, format="json", secure=True).status_code == 404
    )
    assert manager.post(route, {}, format="json", secure=True).status_code == 404
    assert manager.delete(route, secure=True).status_code == 404
    claim.refresh_from_db()
    assert claim.domain == "example.com" and claim.proof == proof and claim.verified_at is None

    # The DNS query runs outside the transaction. Revoking ownership during
    # that boundary must invalidate the proof before atomic completion.
    def revoke_while_resolving(*args):
        AccountMembership.objects.filter(account=foreign, user=owner).update(is_active=False)
        return True

    monkeypatch.setattr("apps.security.saml_domains._proof_present", revoke_while_resolving)
    assert foreign_client.post(route, {}, format="json", secure=True).status_code == 404
    claim.refresh_from_db()
    assert claim.verified_at is None and claim.verified_until is None


def test_same_domain_renewal_keeps_original_expiry_and_consumes_new_proof(configured, monkeypatch):  # noqa: F811
    workspace, _, _, _, _, _, _, owner, _ = configured
    route = f"/control/v2/workspaces/{workspace.id}/saml/domain/"
    visitor = APIClient()
    denied = "https://frontend.example.invalid/login/saml?unavailable=1"
    # Use a shorter first verified deadline to prove a successful renewal differs.
    now = timezone.now()
    config = WorkspaceSAMLConfiguration.objects.get(account=workspace)
    first = owner.put(route, {"domain": "example.com"}, format="json", secure=True)
    first_proof = first.data["txt_value"]
    monkeypatch.setattr("apps.security.saml_domains._proof_present", lambda *a: True)
    assert owner.post(route, {}, format="json", secure=True).status_code == 200
    claim = WorkspaceSAMLDomain.objects.get(configuration=config)
    assert claim.proof == ""
    old_deadline = now + timedelta(minutes=10)
    WorkspaceSAMLDomain.objects.filter(pk=claim.pk).update(verified_until=old_deadline)
    renewal = owner.put(route, {"domain": "EXAMPLE.COM"}, format="json", secure=True)
    assert renewal.status_code == 200 and renewal.data["status"] == "renewing"
    assert renewal.data["txt_value"] != first_proof
    claim.refresh_from_db()
    assert claim.verified_until == old_deadline
    assert visitor.get(DISCOVER, {"domain": "example.com"}, secure=True)["Location"] != denied
    monkeypatch.setattr("apps.security.saml_domains._proof_present", lambda *a: False)
    assert owner.post(route, {}, format="json", secure=True).status_code == 400
    claim.refresh_from_db()
    assert claim.verified_until == old_deadline
    # No old proof may authorize discovery after the lease actually expires.
    WorkspaceSAMLDomain.objects.filter(pk=claim.pk).update(
        verified_until=now - timedelta(seconds=1)
    )
    assert visitor.get(DISCOVER, {"domain": "example.com"}, secure=True)["Location"] == denied
    monkeypatch.setattr("apps.security.saml_domains._proof_present", lambda *a: True)
    verified = owner.post(route, {}, format="json", secure=True)
    assert verified.status_code == 200 and verified.data["status"] == "verified"
    claim.refresh_from_db()
    assert claim.verified_until > old_deadline and claim.proof == ""
    assert owner.post(route, {}, format="json", secure=True).status_code == 400
    different = owner.put(route, {"domain": "different.com"}, format="json", secure=True)
    assert different.data["status"] == "pending"
    assert visitor.get(DISCOVER, {"domain": "example.com"}, secure=True)["Location"] == denied
    assert visitor.get(DISCOVER, {"domain": "different.com"}, secure=True)["Location"] == denied
