"""Actual control API regression: no tenant or login activation bypass."""

import io
from datetime import timedelta

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.core.management.base import CommandError
from django.utils import timezone
from rest_framework.test import APIClient

from apps.controlplane.base import _issue_control_token
from apps.controlplane.models import AccountMembership, ControlToken, UserMFA, WorkspaceAuditEvent
from apps.security.models import WorkspaceSAMLConfiguration
from apps.webhooks.models import Account
from tests.enterprise_fixtures import enterprise_contract

pytestmark = pytest.mark.django_db


@pytest.fixture(scope="module")
def certificate():
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Local test IdP")])
    now = timezone.now()
    return (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(subject)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(days=1))
        .not_valid_after(now + timedelta(days=1))
        .sign(key, hashes.SHA256())
        .public_bytes(serialization.Encoding.PEM)
        .decode("ascii")
    )


@pytest.fixture
def owner():
    user = get_user_model().objects.create_user("owner@example.invalid")
    account = Account.objects.create(name="Owner workspace", slug="owner")
    AccountMembership.objects.create(account=account, user=user, role=AccountMembership.Role.OWNER)
    UserMFA.objects.create(
        user=user,
        encrypted_secret="test-only-no-runtime-decrypt",
        confirmed_at=timezone.now(),
    )
    client, token = client_for(user)
    return user, account, client, token


def client_for(user, name="Dashboard session"):
    token, raw = _issue_control_token(user, name=name, mfa_verified=True)
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {raw}")
    return client, token


def route(account):
    return f"/control/v2/workspaces/{account.id}/saml/"


def grant(account, *, expired=False):
    return WorkspaceSAMLConfiguration.objects.create(
        account=account,
        enterprise_contract=enterprise_contract(account, expired=expired),
    )


def payload(certificate):
    return {
        "idp_entity_id": "urn:example:company:idp",
        "idp_sso_url": "https://idp.example.invalid/sso",
        "idp_signing_certificate": certificate,
    }


def test_owner_can_stage_only_and_no_certificate_or_login_is_returned(owner, certificate):
    user, account, client, _ = owner
    config = grant(account)
    get = client.get(route(account), secure=True)
    assert get.status_code == 200
    assert get.data["status"] == "unconfigured"
    assert get.data["runtime_available"] is False

    put = client.put(route(account), payload(certificate), format="json", secure=True)
    assert put.status_code == 200, put.content
    assert put["Cache-Control"] == "private, no-store"
    assert put.data["status"] == "draft" and not put.data["runtime_available"]
    assert "idp_signing_certificate" not in put.data
    assert "BEGIN CERTIFICATE" not in str(put.data)
    assert "token" not in put.data
    config.refresh_from_db()
    assert config.idp_signing_certificate == certificate
    assert put.data["certificate_sha256"] == config.certificate_sha256
    assert config.idp_sso_url == payload(certificate)["idp_sso_url"]
    assert (
        WorkspaceAuditEvent.objects.filter(
            account=account,
            actor=user,
            action="saml.configuration.updated",
        ).count()
        == 1
    )
    assert client.get(route(account), secure=True).data == put.data


def test_requires_explicit_unexpired_custom_contract(owner, certificate):
    _, account, client, _ = owner
    assert client.get(route(account), secure=True).status_code == 403
    assert (
        client.put(route(account), payload(certificate), format="json", secure=True).status_code
        == 403
    )
    grant(account, expired=True)
    assert client.get(route(account), secure=True).status_code == 403


def test_does_not_allow_cross_workspace_or_admin(owner, certificate):
    user, account, client, _ = owner
    other = Account.objects.create(name="Other workspace", slug="other")
    other_config = grant(other)
    grant(account)
    assert client.get(route(other), secure=True).status_code == 404
    assert (
        client.put(route(other), payload(certificate), format="json", secure=True).status_code
        == 404
    )
    other_config.refresh_from_db()
    assert not other_config.idp_signing_certificate
    membership = AccountMembership.objects.get(account=account, user=user)
    membership.role = AccountMembership.Role.ADMIN
    membership.save(update_fields=["role"])
    assert client.get(route(account), secure=True).status_code == 403
    assert (
        client.put(route(account), payload(certificate), format="json", secure=True).status_code
        == 403
    )


def test_management_tokens_and_stale_sessions_denied(owner):
    user, account, client, token = owner
    grant(account)
    management, _ = client_for(user, "Management API access")
    assert management.get(route(account), secure=True).status_code == 403
    ControlToken.objects.filter(pk=token.pk).update(
        mfa_verified_at=timezone.now() - timedelta(minutes=21),
    )
    assert client.get(route(account), secure=True).status_code == 403
    token.revoke()
    assert client.get(route(account), secure=True).status_code == 401


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("idp_entity_id", "not an absolute URI"),
        ("idp_sso_url", "http://idp.example.invalid/sso"),
        ("idp_sso_url", "https://u:p@idp.example.invalid/sso"),
        ("idp_sso_url", "https://idp.example.invalid/sso#fragment"),
        ("idp_sso_url", "https://idp.example.invalid/sso?RelayState=attacker"),
        ("idp_signing_certificate", "-----BEGIN PRIVATE KEY-----\nabc\n-----END PRIVATE KEY-----"),
        ("runtime_available", True),
        ("contract_expires_at", "2099-01-01T00:00:00Z"),
        ("account_id", "attacker-selected-workspace"),
    ],
)
def test_rejects_untrusted_configuration_without_mutation(owner, certificate, field, value):
    _, account, client, _ = owner
    config = grant(account)
    data = payload(certificate)
    data[field] = value
    assert client.put(route(account), data, format="json", secure=True).status_code == 400
    config.refresh_from_db()
    assert not config.idp_signing_certificate
    assert WorkspaceAuditEvent.objects.filter(account=account).count() == 0


def test_rejects_multiple_certificates(owner, certificate):
    _, account, client, _ = owner
    grant(account)
    assert (
        client.put(
            route(account),
            payload(certificate + certificate),
            format="json",
            secure=True,
        ).status_code
        == 400
    )


def test_operator_contract_entitlement_is_expiring_and_revocable(owner):
    _, account, client, _ = owner
    now = timezone.now()
    with pytest.raises(CommandError):
        call_command(
            "stage_workspace_saml",
            account.id,
            contract_expires_at=(now + timedelta(days=1)).isoformat(),
        )
    assert client.get(route(account), secure=True).status_code == 403
    call_command(
        "record_enterprise_contract",
        account.id,
        approve_reference="fixture-approved-commercial-reference",
        valid_from=(now - timedelta(minutes=1)).isoformat(),
        valid_until=(now + timedelta(days=1)).isoformat(),
        stdout=io.StringIO(),
    )
    assert client.get(route(account), secure=True).status_code == 200
    call_command(
        "record_enterprise_contract",
        account.id,
        revoke_reference="fixture-approved-commercial-reference",
        stdout=io.StringIO(),
    )
    assert client.get(route(account), secure=True).status_code == 403
    assert WorkspaceAuditEvent.objects.filter(
        account=account, action="billing.enterprise_contract.revoked"
    ).exists()


@pytest.mark.parametrize("kind", ["expired", "future", "weak_key", "wrong_usage"])
def test_rejects_unsafe_signing_certificate(owner, kind):
    _, account, client, _ = owner
    config = grant(account)
    now = timezone.now()
    start = now - timedelta(days=2) if kind != "future" else now + timedelta(days=1)
    end = now - timedelta(days=1) if kind == "expired" else now + timedelta(days=2)
    key = rsa.generate_private_key(
        public_exponent=65537,
        key_size=1024 if kind == "weak_key" else 2048,
    )
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Local test IdP")])
    builder = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(subject)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(start)
        .not_valid_after(end)
    )
    if kind == "wrong_usage":
        builder = builder.add_extension(
            x509.KeyUsage(
                digital_signature=False,
                content_commitment=False,
                key_encipherment=True,
                data_encipherment=False,
                key_agreement=False,
                key_cert_sign=False,
                crl_sign=False,
                encipher_only=False,
                decipher_only=False,
            ),
            critical=True,
        )
    cert = (
        builder.sign(key, hashes.SHA256())
        .public_bytes(
            serialization.Encoding.PEM,
        )
        .decode("ascii")
    )
    response = client.put(route(account), payload(cert), format="json", secure=True)
    assert response.status_code == 400
    config.refresh_from_db()
    assert not config.idp_signing_certificate


def test_inactive_membership_and_workspace_are_denied(owner, certificate):
    user, account, client, _ = owner
    grant(account)
    membership = AccountMembership.objects.get(account=account, user=user)
    membership.is_active = False
    membership.save(update_fields=["is_active"])
    assert (
        client.put(route(account), payload(certificate), format="json", secure=True).status_code
        == 404
    )
    membership.is_active = True
    membership.save(update_fields=["is_active"])
    account.is_active = False
    account.save(update_fields=["is_active"])
    assert client.get(route(account), secure=True).status_code == 404


def test_canonical_entitlement_automatically_opens_setup_for_every_paid_owner(owner, certificate):
    user, first, client, _ = owner
    second = Account.objects.create(name="Second enterprise", slug="second-enterprise")
    AccountMembership.objects.create(account=second, user=user, role=AccountMembership.Role.OWNER)
    for account in [first, second]:
        enterprise_contract(account)
        assert not WorkspaceSAMLConfiguration.objects.filter(account=account).exists()
        assert client.get(route(account), secure=True).status_code == 200
        assert (
            client.put(route(account), payload(certificate), format="json", secure=True).status_code
            == 200
        )
    assert WorkspaceSAMLConfiguration.objects.filter(account__in=[first, second]).count() == 2


def test_old_pilot_entitlement_never_grants_enterprise_and_replacement_clears_trust(
    owner, certificate
):
    from django.db import IntegrityError, transaction

    from apps.billing.models import WorkspaceEnterpriseContract

    _, account, client, _ = owner
    # The retired column cannot be written by an older rolling binary.
    with pytest.raises(IntegrityError), transaction.atomic():
        WorkspaceSAMLConfiguration.objects.create(
            account=account,
            contract_expires_at=timezone.now() + timedelta(days=2),
        )
    legacy = WorkspaceSAMLConfiguration.objects.create(account=account)
    assert client.get(route(account), secure=True).status_code == 403
    first = enterprise_contract(account)
    assert (
        client.put(route(account), payload(certificate), format="json", secure=True).status_code
        == 200
    )
    legacy.refresh_from_db()
    assert legacy.enterprise_contract_id == first.pk
    assert legacy.contract_expires_at is None
    old_revision = legacy.revision
    WorkspaceEnterpriseContract.objects.filter(pk=first.pk).update(status="revoked")
    assert client.get(route(account), secure=True).status_code == 403
    replacement = enterprise_contract(account)
    result = client.get(route(account), secure=True)
    assert result.status_code == 200 and result.data["status"] == "unconfigured"
    legacy.refresh_from_db()
    assert legacy.enterprise_contract_id == replacement.pk
    assert legacy.revision != old_revision
    assert not legacy.idp_signing_certificate


@pytest.mark.django_db(transaction=True)
def test_saml_configuration_waits_for_owner_before_workspace(owner):
    """Team mutations already holding the actor user must still lock the workspace."""
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    from django.db import close_old_connections, connection, connections, transaction

    if connection.vendor != "postgresql":
        pytest.skip("PostgreSQL row locks required")
    user, account, client, _ = owner
    grant(account)
    attempted_user_lock = Event()
    user_table = connection.ops.quote_name(get_user_model()._meta.db_table)

    def mark_user_lock(execute, sql, params, many, context):
        if "FOR UPDATE" in sql.upper() and user_table in sql:
            attempted_user_lock.set()
        return execute(sql, params, many, context)

    def configure():
        close_old_connections()
        try:
            with connection.execute_wrapper(mark_user_lock):
                return client.get(route(account), secure=True).status_code
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=1) as pool:
        with transaction.atomic():
            get_user_model().objects.select_for_update().get(pk=user.pk)
            pending = pool.submit(configure)
            assert attempted_user_lock.wait(5), "SAML configuration did not attempt owner lock"
            # A joined workspace-first lock would make this NOWAIT fail, exactly
            # the inverse acquisition that previously deadlocked team mutations.
            Account.objects.select_for_update(nowait=True).get(pk=account.pk)
        assert pending.result(timeout=8) == 200


@pytest.mark.django_db(transaction=True)
def test_saml_binding_fails_closed_on_busy_member(owner, certificate):
    from concurrent.futures import ThreadPoolExecutor

    from django.db import close_old_connections, connection, connections, transaction

    from apps.security.models import WorkspaceSAMLBinding

    if connection.vendor != "postgresql":
        pytest.skip("PostgreSQL row locks required")
    _, account, client, _ = owner
    grant(account)
    result = client.put(route(account), payload(certificate), format="json", secure=True)
    assert result.status_code == 200
    member_user = get_user_model().objects.create_user("busy-member@example.invalid")
    member = AccountMembership.objects.create(
        account=account, user=member_user, role=AccountMembership.Role.DEVELOPER,
    )

    def bind():
        close_old_connections()
        try:
            return client.put(
                route(account) + f"members/{member.pk}/",
                {"subject": "busy-immutable-subject"}, format="json", secure=True,
            ).status_code
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=1) as pool, transaction.atomic():
        get_user_model().objects.select_for_update().get(pk=member_user.pk)
        assert pool.submit(bind).result(timeout=5) == 400
    assert not WorkspaceSAMLBinding.objects.filter(membership=member).exists()


@pytest.mark.django_db(transaction=True)
def test_public_saml_start_fails_closed_on_busy_workspace(owner, settings):
    from concurrent.futures import ThreadPoolExecutor

    from django.db import close_old_connections, connection, connections, transaction

    if connection.vendor != "postgresql":
        pytest.skip("PostgreSQL row locks required")
    _, account, _, _ = owner
    grant(account)
    settings.HOOKSTRIDE_SAML_SP_ORIGIN = "https://api.example.invalid"
    settings.HOOKSTRIDE_FRONTEND_ORIGIN = "https://frontend.example.invalid"

    def start():
        close_old_connections()
        try:
            return APIClient().get(
                f"/control/v2/auth/saml/{account.pk}/start/", secure=True,
            ).status_code
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=1) as pool, transaction.atomic():
        Account.objects.select_for_update().get(pk=account.pk)
        assert pool.submit(start).result(timeout=5) == 400

@pytest.mark.parametrize("provider,plan,expected", [
    ("direct", "team", 200), ("manual", "team", 200),
    ("direct", "flex", 403), ("direct", "free", 403),
    ("rapidapi", "team", 403),
])
def test_automatic_standard_paid_saml_entitlement(owner, certificate, provider, plan, expected):
    from apps.billing.models import WorkspaceEnterpriseContract
    from apps.controlplane.models import ProjectSubscription
    from apps.webhooks.models import Project

    _, account, client, _ = owner
    project = Project.objects.create(account=account, name="Paid project", slug="paid")
    subscription = ProjectSubscription.objects.create(
        project=project, provider=provider, plan_code=plan, status="active",
        current_period_end=timezone.now() + timedelta(days=30),
    )
    assert client.get(route(account), secure=True).status_code == expected
    response = client.put(route(account), payload(certificate), format="json", secure=True)
    assert response.status_code == expected, response.content
    if expected == 200:
        config = WorkspaceSAMLConfiguration.objects.get(account=account)
        assert config.team_subscription_id == subscription.pk and config.team_subscription_epoch
        assert not config.enterprise_contract_id
    else:
        assert not WorkspaceSAMLConfiguration.objects.filter(account=account).exists()
    assert not WorkspaceEnterpriseContract.objects.filter(workspace=account).exists()


def test_paid_subscription_from_another_workspace_does_not_authorize_saml(owner, certificate):
    from apps.controlplane.models import ProjectSubscription
    from apps.webhooks.models import Project

    user, account, client, _ = owner
    other = Account.objects.create(name="Other paid workspace", slug="foreign-paid")
    AccountMembership.objects.create(account=other, user=user, role=AccountMembership.Role.OWNER)
    project = Project.objects.create(account=other, name="Paid project", slug="paid")
    subscription = ProjectSubscription.objects.create(
        project=project, provider="direct", plan_code="team", status="active",
        current_period_end=timezone.now() + timedelta(days=30),
    )
    assert (
        client.put(route(other), payload(certificate), format="json", secure=True).status_code
        == 200
    )
    assert client.get(route(account), secure=True).status_code == 403
    assert (
        client.put(route(account), payload(certificate), format="json", secure=True).status_code
        == 403
    )
    foreign = WorkspaceSAMLConfiguration.objects.get(account=other)
    # Corrupted internal reference cannot grant a formerly free workspace.
    from apps.security.saml_entitlement import saml_contract
    poisoned = WorkspaceSAMLConfiguration.objects.create(
        account=account, team_subscription_id=subscription.pk,
        team_subscription_epoch=foreign.team_subscription_epoch,
    )
    assert saml_contract(poisoned) is None


def test_team_paid_deadline_elapsed_without_any_intervening_write_never_revives(owner):
    import time

    from apps.controlplane.models import ProjectSubscription
    from apps.security.saml_entitlement import saml_contract
    from apps.webhooks.models import Project

    _, account, client, _ = owner
    project = Project.objects.create(account=account, name="Paid project", slug="paid")
    deadline = timezone.now() + timedelta(seconds=3)
    subscription = ProjectSubscription.objects.create(
        project=project, provider="direct", plan_code="team", status="active",
        current_period_end=deadline,
    )
    assert client.get(route(account), secure=True).status_code == 200
    config = WorkspaceSAMLConfiguration.objects.get(account=account)
    epoch = config.team_subscription_epoch
    assert saml_contract(config) is not None
    # No DB write, expiry task or read during the gap: the renewal must
    # compare against the *previous* actual deadline and fence old trust.
    time.sleep(max(0, (deadline - timezone.now()).total_seconds()) + 0.05)
    ProjectSubscription.objects.filter(pk=subscription.pk).update(
        current_period_end=timezone.now() + timedelta(days=30),
    )
    assert saml_contract(config) is None
    assert client.get(route(account), secure=True).status_code == 200
    config.refresh_from_db()
    assert config.team_subscription_epoch != epoch
