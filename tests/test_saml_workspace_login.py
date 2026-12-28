"""Exercise real signed response, browser correlation, MFA and tenant confinement."""

import time
from datetime import timedelta
from urllib.parse import parse_qs, urlencode, urlsplit

import pytest
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.utils import timezone
from rest_framework.test import APIClient

from apps.controlplane.base import _issue_control_token
from apps.controlplane.models import AccountMembership, ControlToken, UserMFA
from apps.security.mfa import _encrypt, _totp
from apps.security.models import WorkspaceSAMLConfiguration, WorkspaceSAMLTransaction
from apps.security.saml_assertions import SAML
from apps.security.saml_login import COOKIE, sp_values
from apps.webhooks.models import Account, Project
from tests.enterprise_fixtures import enterprise_contract
from tests.test_saml_assertions import IDP, _certificate, _document, _sign

SECRET = "ABCDEFGHIJKLMNOPABCDEFGHIJKLMNOP"
pytestmark = pytest.mark.django_db


@pytest.fixture
def configured(settings, tmp_path, request):
    cache.clear()
    settings.HOOKSTRIDE_SAML_SP_ORIGIN = "https://api.example.invalid"
    settings.HOOKSTRIDE_FRONTEND_ORIGIN = "https://frontend.example.invalid"
    user = get_user_model().objects.create_user("owner@example.invalid")
    workspace = Account.objects.create(name="SSO workspace", slug="sso-workspace")
    second = Account.objects.create(name="Another workspace", slug="another-workspace")
    owner = AccountMembership.objects.create(
        user=user,
        account=workspace,
        role=AccountMembership.Role.OWNER,
    )
    AccountMembership.objects.create(user=user, account=second, role=AccountMembership.Role.OWNER)
    own_project = Project.objects.create(account=workspace, name="Project", slug="own")
    other_project = Project.objects.create(account=second, name="Other", slug="other")
    UserMFA.objects.create(
        user=user,
        encrypted_secret=_encrypt(SECRET),
        confirmed_at=timezone.now(),
    )
    if getattr(request, "param", "custom") == "team":
        from apps.controlplane.models import ProjectSubscription

        ProjectSubscription.objects.create(
            project=own_project, provider="direct", plan_code="team", status="active",
            current_period_end=timezone.now() + timedelta(days=30),
        )
    else:
        WorkspaceSAMLConfiguration.objects.create(
            account=workspace,
            enterprise_contract=enterprise_contract(workspace),
        )
    key, cert, _ = _certificate(tmp_path, "idp")
    management = APIClient()
    _, raw = _issue_control_token(user, mfa_verified=True)
    management.credentials(HTTP_AUTHORIZATION=f"Bearer {raw}")
    route = f"/control/v2/workspaces/{workspace.id}/saml/"
    reply = management.put(
        route,
        {
            "idp_entity_id": IDP,
            "idp_sso_url": "https://idp.example.invalid/sso",
            "idp_signing_certificate": cert.read_text(),
        },
        format="json",
        secure=True,
    )
    assert reply.status_code == 200, reply.content
    assert reply.data["runtime_available"]
    binding = route + f"members/{owner.id}/"
    reply = management.put(
        binding, {"subject": "employee-immutable-id"}, format="json", secure=True
    )
    assert reply.status_code == 200, reply.content
    return workspace, second, own_project, other_project, owner, key, cert, management, binding


def _start_and_sign(fixture, tmp_path, *, discovery=False):
    workspace, _, _, _, _, key, cert, _, _ = fixture
    client = APIClient()
    start_url = f"/control/v2/auth/saml/{workspace.id}/start/"
    result = (
        client.get("/control/v2/auth/saml/discover/", {"domain": "example.com"}, secure=True)
        if discovery
        else client.get(start_url, secure=True)
    )
    assert result.status_code == 302, result.content
    assert result.cookies[COOKIE]["httponly"] and result.cookies[COOKIE]["secure"]
    relay = parse_qs(urlsplit(result["Location"]).query)["RelayState"][0]
    transaction = WorkspaceSAMLTransaction.objects.get(configuration__account=workspace)
    root = _document()
    entity, acs = sp_values(workspace.id)
    root.set("Destination", acs)
    root.set("InResponseTo", transaction.request_id)
    root.find(".//" + SAML + "Audience").text = entity
    data = root.find(".//" + SAML + "SubjectConfirmationData")
    data.set("Recipient", acs)
    data.set("InResponseTo", transaction.request_id)
    encoded = _sign(tmp_path, root, key, cert)
    payload = {"RelayState": relay, "SAMLResponse": encoded}
    return client, start_url.replace("/start/", "/acs/"), payload


def _complete(client, challenge):
    return client.post(
        "/control/v2/auth/saml/complete/",
        {
            "challenge": challenge,
            "code": _totp(SECRET, int(time.time()) // 30),
        },
        format="json",
        secure=True,
    )


@pytest.mark.parametrize("configured", ["custom", "team"], indirect=True)
@pytest.mark.parametrize("domain_discovery", [False, True])
def test_signed_saml_login_and_scope(configured, tmp_path, settings, monkeypatch, domain_discovery):
    workspace, second, own, other, owner, _, _, manager, binding = configured
    if domain_discovery:
        route = f"/control/v2/workspaces/{workspace.id}/saml/domain/"
        assert (
            manager.put(route, {"domain": "example.com"}, format="json", secure=True).status_code
            == 200
        )
        monkeypatch.setattr("apps.security.saml_domains._proof_present", lambda *a: True)
        assert manager.post(route, {}, format="json", secure=True).status_code == 200
    client, acs, payload = _start_and_sign(configured, tmp_path, discovery=domain_discovery)
    # The same signed response and RelayState alone are insufficient.
    stranger = APIClient()
    assert (
        stranger.post(
            acs, urlencode(payload), content_type="application/x-www-form-urlencoded", secure=True
        ).status_code
        == 400
    )
    browser_cookie = client.cookies[COOKIE].value
    accepted = client.post(
        acs, urlencode(payload), content_type="application/x-www-form-urlencoded", secure=True
    )
    assert accepted.status_code == 302, accepted.content
    assert accepted["Location"].startswith("https://frontend.example.invalid/login/saml/complete#")
    challenge = parse_qs(urlsplit(accepted["Location"]).fragment)["challenge"][0]
    client.cookies[COOKIE] = browser_cookie
    assert (
        client.post(
            acs, urlencode(payload), content_type="application/x-www-form-urlencoded", secure=True
        ).status_code
        == 400
    )
    # No credential before local MFA; never use the global MFA challenge route.
    assert (
        client.post(
            "/control/v2/auth/mfa/complete/",
            {
                "challenge": challenge,
                "code": _totp(SECRET, int(time.time()) // 30),
            },
            format="json",
            secure=True,
        ).status_code
        == 400
    )
    completed = _complete(client, challenge)
    assert completed.status_code == 200, completed.content
    token = completed.data["token"]
    assert token.startswith("whrsam_")
    assert ControlToken.objects.get(login_method="saml").mfa_verified_at
    assert _complete(client, challenge).status_code == 400
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {token}")
    profile = client.get("/control/v2/me/")
    assert profile.status_code == 200, profile.content
    assert profile.data["user"]["authentication_method"] == "saml"
    assert {item["account_id"] for item in profile.data["memberships"]} == {str(workspace.id)}
    assert client.get("/control/v2/projects/").status_code == 200
    assert client.get(f"/control/v2/projects/{own.id}/").status_code == 200
    assert client.get(f"/control/v2/projects/{other.id}/").status_code == 403
    # The same SAML workspace boundary applies to delivery SSE invalidation.
    assert client.get(f"/control/v2/projects/{own.id}/events/revision/").status_code == 409
    assert client.get(f"/control/v2/projects/{other.id}/events/revision/").status_code == 403
    # Polling control is canonical v2 and confined to this SAML workspace.
    missing = "00000000-0000-4000-8000-000000000001"
    own_polling = f"/control/v2/projects/{own.id}/destinations/{missing}/polling/consumers/"
    other_polling = f"/control/v2/projects/{other.id}/destinations/{missing}/polling/consumers/"
    assert client.get(own_polling).status_code == 404
    assert client.get(other_polling).status_code == 403
    assert client.post(other_polling, {"name": "foreign"}, format="json").status_code == 403
    # Routing samples retain the session's exact workspace and source scope.
    from django.test import override_settings

    from apps.ingress.models import IncomingSource

    with override_settings(
        WEBHOOK_INGRESS_ENABLED=True,
        WEBHOOK_INGRESS_ENCRYPTION_KEY="YWFhYWFhYWFhYWFhYWFhYWFhYWFhYWFhYWFhYWFhYWE=",
    ):
        source = IncomingSource.objects.create(
            project=own,
            name="Preview",
            provider="custom",
            routing="rules",
            signing_secret="fixture-routing-preview-key",
        )
        other_source = IncomingSource.objects.create(
            project=other,
            name="Other",
            provider="custom",
            routing="rules",
            signing_secret="other-fixture-routing-key",
        )
        path = f"/control/v2/projects/{own.id}/incoming/sources/{source.id}/routing-preview/"
        sample = {"event_type": "order.created", "payload": {}}
        assert client.post(path, sample, format="json").status_code == 200
        assert (
            client.post(
                path.replace(str(source.id), str(other_source.id)),
                sample,
                format="json",
            ).status_code
            == 404
        )
        assert (
            client.post(
                path.replace(str(own.id), str(other.id)).replace(
                    str(source.id), str(other_source.id)
                ),
                sample,
                format="json",
            ).status_code
            == 403
        )
    # Lifecycle belongs to the authenticated SAML workspace and exact source.
    from apps.ingress.models import IncomingSource

    settings.WEBHOOK_INGRESS_ENABLED = True
    settings.WEBHOOK_INGRESS_ENCRYPTION_KEY = "YWFhYWFhYWFhYWFhYWFhYWFhYWFhYWFhYWFhYWFhYWE="
    source = IncomingSource.objects.create(
        project=own,
        name="Owned source",
        provider="custom",
        signing_secret="fixture-secret",
    )
    foreign = IncomingSource.objects.create(
        project=other,
        name="Foreign source",
        provider="custom",
        signing_secret="fixture-secret",
    )
    own_lifecycle = f"/control/v2/projects/{own.id}/incoming/sources/{source.id}/lifecycle/"
    cross_source = f"/control/v2/projects/{own.id}/incoming/sources/{foreign.id}/lifecycle/"
    cross_project = f"/control/v2/projects/{other.id}/incoming/sources/{foreign.id}/lifecycle/"
    assert client.get(own_lifecycle).status_code == 200
    assert client.patch(own_lifecycle, {"is_active": False}, format="json").status_code == 200
    assert client.get(cross_source).status_code == 404
    assert client.get(cross_project).status_code == 403
    assert client.patch(cross_project, {"is_active": False}, format="json").status_code == 403
    foreign.refresh_from_db()
    assert foreign.is_active
    assert (
        client.post(
            "/control/v2/projects/",
            {
                "account_id": str(second.id),
                "name": "Cross tenant",
                "slug": "cross",
            },
            format="json",
            secure=True,
        ).status_code
        == 403
    )
    assert client.get(f"/control/v2/workspaces/{second.id}/team/").status_code == 403
    assert client.get("/control/v2/security/management-tokens/").status_code == 403
    assert client.get("/control/v1/me/").status_code == 403
    assert client.get(binding, secure=True).status_code == 403
    AccountMembership.objects.filter(pk=owner.pk).update(is_active=False)
    AccountMembership.objects.filter(pk=owner.pk).update(is_active=True)
    assert client.get("/control/v2/me/").status_code == 401
    assert manager.delete(binding, secure=True).status_code == 204
    assert client.get("/control/v2/me/").status_code == 401


def test_unregistered_subject_denied(configured, tmp_path):
    *_, manager, binding = configured
    assert manager.delete(binding, secure=True).status_code == 204
    client, acs, payload = _start_and_sign(configured, tmp_path)
    assert (
        client.post(
            acs, urlencode(payload), content_type="application/x-www-form-urlencoded", secure=True
        ).status_code
        == 400
    )
    assert not ControlToken.objects.filter(login_method="saml").exists()


def test_exact_member_binding_cannot_cross_workspace(configured):
    workspace, second, _, _, _, _, _, manager, _ = configured
    outsider = get_user_model().objects.create_user("outsider@example.invalid")
    member = AccountMembership.objects.create(
        user=outsider, account=second, role=AccountMembership.Role.OWNER
    )
    route = f"/control/v2/workspaces/{workspace.id}/saml/members/{member.id}/"
    assert (
        manager.put(route, {"subject": "unrelated"}, format="json", secure=True).status_code == 404
    )


def test_disposable_dev_fixture_signs_only_expected_sp_and_subject(tmp_path):
    from types import SimpleNamespace

    from apps.security.saml_assertions import prepare_authentication, verify_response
    from scripts.saml_dev_fixture import Fixture

    directory = tmp_path / "isolated"
    directory.mkdir(mode=0o700)
    fixture = Fixture(
        "11111111-1111-1111-1111-111111111111", "https://fixture.example.invalid/sso", directory
    )
    config = SimpleNamespace(
        idp_entity_id=fixture.issuer,
        idp_sso_url=fixture.public_sso,
        idp_signing_certificate=fixture.cert.read_text(),
        certificate_expires_at=timezone.now() + timedelta(days=1),
    )
    request_id, redirect = prepare_authentication(
        config=config,
        entity_id=fixture.entity_id,
        acs_url=fixture.acs,
        relay_state="x" * 43,
    )
    query = parse_qs(urlsplit(redirect).query)
    nonce = fixture.start(query)
    with pytest.raises(ValueError):
        fixture.complete(nonce, "incorrect")
    relay, response = fixture.complete(nonce, fixture.passcode)
    proof = verify_response(
        response,
        config=config,
        entity_id=fixture.entity_id,
        acs_url=fixture.acs,
        request_id=request_id,
    )
    assert relay == "x" * 43 and proof.subject == fixture.subject
    with pytest.raises(ValueError):
        fixture.complete(nonce, fixture.passcode)


def test_removed_or_role_changed_membership_cannot_resurrect_saml_binding(configured):
    from apps.security.models import WorkspaceSAMLBinding

    _, _, _, _, member, _, _, manager, binding = configured
    assert manager.get(binding, secure=True).data["bound"] is True
    # Same update_fields as legacy invitation/removal paths and bulk mutation
    # by a previous binary: auto_now is intentionally not sent.
    original_timestamp = member.updated_at
    AccountMembership.objects.filter(pk=member.pk).update(is_active=False)
    AccountMembership.objects.filter(pk=member.pk).update(is_active=True)
    member.refresh_from_db()
    assert member.updated_at == original_timestamp
    assert WorkspaceSAMLBinding.objects.get(membership=member).invalidated_at is not None
    assert manager.get(binding, secure=True).data["bound"] is False

    assert (
        manager.put(
            binding, {"subject": "fresh-idp-subject"}, format="json", secure=True
        ).status_code
        == 200
    )
    member.role = AccountMembership.Role.VIEWER
    member.save(update_fields=["role"])
    member.role = AccountMembership.Role.OWNER
    member.save(update_fields=["role"])
    assert manager.get(binding, secure=True).data["bound"] is False


def test_public_saml_start_throttles_unauthenticated_requests(configured, settings):
    settings.CONTROL_AUTH_RATE = "1/hour"
    settings.TRUSTED_PROXY_CIDRS = []
    workspace, *_ = configured
    client = APIClient()
    url = f"/control/v2/auth/saml/{workspace.id}/start/"
    assert client.get(url, secure=True, HTTP_X_FORWARDED_FOR="192.0.2.1").status_code == 302
    assert client.get(url, secure=True, HTTP_X_FORWARDED_FOR="192.0.2.2").status_code == 429
    assert WorkspaceSAMLTransaction.objects.filter(configuration__account=workspace).count() == 1


@pytest.mark.django_db(transaction=True)
def test_parallel_signed_acs_can_consume_browser_transaction_only_once(configured, tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    from django.db import close_old_connections, connection, connections

    from apps.security.models import WorkspaceSAMLHandoff, WorkspaceSAMLReplayReceipt

    if connection.vendor != "postgresql":
        pytest.skip("Requires PostgreSQL row-lock semantics; run against disposable Postgres.")
    client, acs, payload = _start_and_sign(configured, tmp_path)
    browser = client.cookies[COOKIE].value
    barrier = Barrier(2)

    def callback():
        close_old_connections()
        try:
            caller = APIClient()
            caller.cookies[COOKIE] = browser
            barrier.wait(timeout=10)
            return caller.post(
                acs,
                urlencode(payload),
                content_type="application/x-www-form-urlencoded",
                secure=True,
            ).status_code
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(callback) for _ in range(2)]
        results = sorted(future.result(timeout=30) for future in futures)
    assert results == [302, 400]
    assert WorkspaceSAMLHandoff.objects.count() == 1
    assert WorkspaceSAMLReplayReceipt.objects.count() == 2


def test_revoked_or_replaced_commercial_contract_never_resurrects_saml_session(
    configured, tmp_path
):
    from apps.billing.models import WorkspaceEnterpriseContract

    workspace, _, _, _, _, _, _, manager, _ = configured
    config = WorkspaceSAMLConfiguration.objects.get(account=workspace)
    contract = config.enterprise_contract
    client, acs, payload = _start_and_sign(configured, tmp_path)
    accepted = client.post(
        acs, urlencode(payload), content_type="application/x-www-form-urlencoded", secure=True
    )
    assert accepted.status_code == 302, accepted.content
    challenge = parse_qs(urlsplit(accepted["Location"]).fragment)["challenge"][0]
    completed = _complete(client, challenge)
    assert completed.status_code == 200, completed.content
    raw = completed.data["token"]
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {raw}")
    assert client.get("/control/v2/me/", secure=True).status_code == 200
    WorkspaceEnterpriseContract.objects.filter(pk=contract.pk).update(status="revoked")
    assert client.get("/control/v2/me/", secure=True).status_code == 401
    assert (
        APIClient().get(f"/control/v2/auth/saml/{workspace.id}/start/", secure=True).status_code
        == 400
    )
    replacement = enterprise_contract(workspace)
    # The exact old commercial contract is no longer current even though the
    # same workspace is legitimately enrolled in a new Enterprise agreement.
    assert client.get("/control/v2/me/", secure=True).status_code == 401
    owner_path = f"/control/v2/workspaces/{workspace.id}/saml/"
    owner_view = manager.get(owner_path, secure=True)
    assert owner_view.status_code == 200 and owner_view.data["status"] == "unconfigured"
    config.refresh_from_db()
    assert config.enterprise_contract_id == replacement.pk
    assert client.get("/control/v2/me/", secure=True).status_code == 401


def test_signed_saml_advanced_analytics_scope_and_revocation(configured, tmp_path, monkeypatch):
    from django.db import connection

    from apps.events.advanced_analytics import local_snapshot
    from apps.ingress.models import TestingWorkspaceProject
    from apps.security.models import WorkspaceSAMLBinding

    workspace, _, own, other, owner, *_ = configured
    client, acs, payload = _start_and_sign(configured, tmp_path)
    response = client.post(
        acs, urlencode(payload), content_type="application/x-www-form-urlencoded", secure=True
    )
    assert response.status_code == 302
    challenge = parse_qs(urlsplit(response["Location"]).fragment)["challenge"][0]
    verified = _complete(client, challenge)
    assert verified.status_code == 200
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {verified.data['token']}")

    def path(project):
        return f"/control/v2/projects/{project.pk}/advanced-analytics/"

    assert client.get(path(other)).status_code == 403
    # Testing is its own persisted namespace; production Project rows are
    # deliberately constrained to production by the database.
    testing = TestingWorkspaceProject.objects.create(account=workspace, name="Analytics testing")
    assert client.get(path(testing)).status_code == 403
    result = client.get(path(own))
    if connection.vendor != "postgresql":
        assert result.status_code == 503
        return
    assert result.status_code == 200, result.data

    def revoked_during_read(*args):
        result = local_snapshot(*args)
        WorkspaceSAMLBinding.objects.filter(membership=owner).update(invalidated_at=timezone.now())
        return result

    monkeypatch.setattr("apps.events.advanced_analytics.local_snapshot", revoked_during_read)
    result = client.get(path(own))
    assert result.status_code == 401, result.data
    assert "current" not in result.data

@pytest.mark.parametrize("configured", ["team"], indirect=True)
def test_paid_team_signed_session_preserves_renewal_but_never_revives_after_lapse(
    configured, tmp_path, monkeypatch,
):
    from apps.billing.models import WorkspaceEnterpriseContract
    from apps.controlplane.models import ProjectSubscription
    from apps.security.models import WorkspaceSAMLBinding, WorkspaceSAMLDomain

    workspace, _, own, _, _, _, _, manager, binding = configured
    configuration = WorkspaceSAMLConfiguration.objects.get(account=workspace)
    revision = configuration.revision
    epoch = configuration.team_subscription_epoch
    subscription = ProjectSubscription.objects.get(project=own)
    assert configuration.team_subscription_id == subscription.pk and epoch
    assert configuration.enterprise_contract_id is None
    assert not WorkspaceEnterpriseContract.objects.filter(workspace=workspace).exists()
    route = f"/control/v2/workspaces/{workspace.id}/saml/domain/"
    assert (
        manager.put(route, {"domain": "example.com"}, format="json", secure=True).status_code
        == 200
    )
    monkeypatch.setattr("apps.security.saml_domains._proof_present", lambda *a: True)
    assert manager.post(route, {}, format="json", secure=True).status_code == 200
    client, acs, payload = _start_and_sign(configured, tmp_path, discovery=True)
    accepted = client.post(
        acs, urlencode(payload), content_type="application/x-www-form-urlencoded", secure=True,
    )
    assert accepted.status_code == 302, accepted.content
    challenge = parse_qs(urlsplit(accepted["Location"]).fragment)["challenge"][0]
    completed = _complete(client, challenge)
    assert completed.status_code == 200, completed.content
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {completed.data['token']}")

    # An uninterrupted verified renewal does not reset the IdP or existing sessions.
    ProjectSubscription.objects.filter(pk=subscription.pk).update(
        current_period_end=timezone.now() + timedelta(days=60),
    )
    assert client.get("/control/v2/me/", secure=True).status_code == 200
    assert manager.get(binding, secure=True).data["bound"] is True
    configuration.refresh_from_db()
    assert configuration.revision == revision
    assert configuration.team_subscription_epoch == epoch

    # Purchasing the plan is workspace-wide. Archive the backing paid
    # project while retaining the purchase; the SAML session stays scoped
    # and must not admit operations targeting the now-inactive project.
    Project.objects.filter(pk=own.pk).update(is_active=False)
    assert client.get("/control/v2/me/", secure=True).status_code == 200
    assert client.get(f"/control/v2/projects/{own.id}/", secure=True).status_code == 403
    assert manager.get(binding, secure=True).data["bound"] is True
    Project.objects.filter(pk=own.pk).update(is_active=True)
    assert client.get(f"/control/v2/projects/{own.id}/", secure=True).status_code == 200

    # No request occurs during the lapse and repayment, so only the durable
    # DB generation can distinguish the formerly expired grant.
    ProjectSubscription.objects.filter(pk=subscription.pk).update(
        current_period_end=timezone.now() - timedelta(seconds=1),
    )
    ProjectSubscription.objects.filter(pk=subscription.pk).update(
        current_period_end=timezone.now() + timedelta(days=30),
    )
    assert client.get("/control/v2/me/", secure=True).status_code == 401
    anonymous = APIClient()
    assert anonymous.get(
        "/control/v2/auth/saml/discover/", {"domain": "example.com"}, secure=True,
    )["Location"].endswith("/login/saml?unavailable=1")
    assert anonymous.get(
        f"/control/v2/auth/saml/{workspace.id}/start/", secure=True,
    ).status_code == 400
    owner_view = manager.get(f"/control/v2/workspaces/{workspace.id}/saml/", secure=True)
    assert owner_view.status_code == 200 and owner_view.data["status"] == "unconfigured"
    configuration.refresh_from_db()
    assert configuration.revision != revision and configuration.team_subscription_epoch != epoch
    assert not WorkspaceSAMLBinding.objects.filter(configuration=configuration).exists()
    assert not WorkspaceSAMLDomain.objects.filter(configuration=configuration).exists()
    assert client.get("/control/v2/me/", secure=True).status_code == 401


@pytest.mark.parametrize("configured", ["team"], indirect=True)
def test_real_saml_downgrade_rechecks_exact_current_binding(configured, tmp_path, monkeypatch):
    from apps.billing.workspace_downgrade import lock_workspace
    from apps.controlplane.models import ProjectSubscription
    from apps.security.models import WorkspaceSAMLBinding

    workspace, _, own, other, owner, *_ = configured
    subscription = ProjectSubscription.objects.get(project=own)
    subscription.metadata = {"renewal_token": "fixture-only"}
    subscription.save(update_fields=["metadata"])
    manager = configured[-2]
    domain = f"/control/v2/workspaces/{workspace.pk}/saml/domain/"
    assert (
        manager.put(domain, {"domain": "example.com"}, format="json", secure=True).status_code
        == 200
    )
    monkeypatch.setattr("apps.security.saml_domains._proof_present", lambda *a: True)
    assert manager.post(domain, {}, format="json", secure=True).status_code == 200
    client, acs, payload = _start_and_sign(configured, tmp_path, discovery=True)
    accepted = client.post(
        acs, urlencode(payload), content_type="application/x-www-form-urlencoded", secure=True,
    )
    assert accepted.status_code == 302, accepted.content
    challenge = parse_qs(urlsplit(accepted["Location"]).fragment)["challenge"][0]
    completed = _complete(client, challenge)
    assert completed.status_code == 200, completed.content
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {completed.data['token']}")
    data = {
        "target_plan": "free", "expected_paid_until": subscription.current_period_end.isoformat(),
        "confirm": True,
    }
    route = f"/control/v2/projects/{own.pk}/billing/workspace-downgrade/"
    foreign = f"/control/v2/projects/{other.pk}/billing/workspace-downgrade/"
    assert client.post(foreign, data, format="json", secure=True).status_code == 403
    result = client.post(route, data, format="json", secure=True)
    assert result.status_code == 200, result.content
    assert result.data["workspace_downgrade"]["state"] == "nonrenewing"
    subscription.refresh_from_db()
    assert subscription.plan_code == "team" and subscription.metadata == {}

    # Authenticate before revocation and then let the real write guard see
    # the invalidated binding under its own locks.
    subscription.metadata = {"renewal_token": "fixture-second"}
    subscription.save(update_fields=["metadata"])

    def revoke_binding_then_lock(*args, **kwargs):
        WorkspaceSAMLBinding.objects.filter(membership=owner).update(
            invalidated_at=timezone.now(),
        )
        return lock_workspace(*args, **kwargs)

    monkeypatch.setattr(
        "apps.billing.workspace_downgrade.lock_workspace", revoke_binding_then_lock,
    )
    result = client.post(route, data, format="json", secure=True)
    assert result.status_code in {401, 403}, result.content
    subscription.refresh_from_db()
    assert subscription.metadata == {"renewal_token": "fixture-second"}
