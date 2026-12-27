"""Disposable PostgreSQL auth history overlap; never a deployment command."""

import hashlib
import os
import uuid
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.db import IntegrityError, ProgrammingError, connection, transaction
from django.db.migrations.exceptions import IrreversibleError
from django.db.migrations.executor import MigrationExecutor
from django.db.migrations.recorder import MigrationRecorder
from django.urls import Resolver404, resolve
from django.utils import timezone
from rest_framework.exceptions import AuthenticationFailed
from rest_framework.test import APIRequestFactory

from apps.billing.paid_security import paid_security_subscription
from apps.controlplane.authentication import ControlPlaneTokenAuthentication
from apps.controlplane.models import ControlToken
from apps.security.saml_entitlement import saml_contract

CP = "controlplane"
SEC = "security"
BILL = "billing"
MAIN = (CP, "0013_account_email_change")
DEV = (CP, "0016_user_public_identity")
LEGACY_DEFAULTS = (CP, "0014_legacy_overlap_defaults")
AUTH_JOIN = (CP, "0017_join_legacy_defaults_and_login_histories")
PAID = (CP, "0017_projectsubscription_security_entitlement_epoch")
FINAL = (CP, "0020_join_dormant_auth_paid_security")
BILL_MAIN = (BILL, "0005_free_go_allocation")
BILL_DEV = (BILL, "0006_workspaceenterprisecontract")
SEC_DEV = (SEC, "0006_workspacesamlconfiguration_enterprise_contract")
SEC_HARDENED = (SEC, "0007_saml_membership_revocation_search_path")
SEC_PAID = (SEC, "0007_workspacesamlconfiguration_paid_team_authority")
SEC_FINAL = (SEC, "0008_join_paid_saml_and_revocation_histories")


def fixture_token(model, user, *, family="whrctl", method=None):
    prefix = uuid.uuid4().hex[:16]
    raw = f"{family}_{prefix}_synthetic-fixture-only"
    fields = {
        "user_id": user.pk, "name": "Dashboard session",
        "prefix": prefix, "token_hash": hashlib.sha256(raw.encode()).hexdigest(),
        "last_four": raw[-4:], "expires_at": timezone.now() + timedelta(hours=1),
    }
    if method is not None:
        fields["login_method"] = method
    return model.objects.create(**fields), raw


def assert_denied(raw):
    request = APIRequestFactory().get("/", HTTP_AUTHORIZATION=f"Bearer {raw}")
    try:
        ControlPlaneTokenAuthentication().authenticate(request)
    except AuthenticationFailed:
        return
    raise AssertionError("Dormant SAML token was accepted as global authority")


def assert_legacy_auth(raw, user_id):
    request = APIRequestFactory().get("/", HTTP_AUTHORIZATION=f"Bearer {raw}")
    user, token = ControlPlaneTokenAuthentication().authenticate(request)
    assert user.pk == user_id and token.login_method is None


def create_synthetic_saml(apps, user, account, membership):
    configuration = apps.get_model(SEC, "WorkspaceSAMLConfiguration").objects.create(
        account_id=account.pk,
    )
    binding = apps.get_model(SEC, "WorkspaceSAMLBinding").objects.create(
        membership_id=membership.pk, configuration=configuration,
        configuration_revision=configuration.revision,
        trust_updated_at=configuration.updated_at,
        subject_digest=hashlib.sha256(b"synthetic subject").hexdigest(),
        membership_updated_at=membership.updated_at,
    )
    token, raw = fixture_token(
        apps.get_model(CP, "ControlToken"), user, family="whrsam", method="saml",
    )
    apps.get_model(SEC, "WorkspaceSAMLSession").objects.create(
        token_id=token.pk, binding_id=binding.pk,
        configuration_revision=configuration.revision,
    )
    return configuration, binding, token, raw


def assert_restricted_revocation_scope(member, binding, new):
    Member = new.get_model(CP, "AccountMembership")
    with connection.cursor() as cursor:
        cursor.execute(
            """SELECT p.proconfig,p.prosecdef FROM pg_catalog.pg_trigger t
               JOIN pg_catalog.pg_proc p ON p.oid=t.tgfoid
               WHERE t.tgname='hookstride_saml_membership_revocation'"""
        )
        assert cursor.fetchone() == (["search_path=pg_catalog"], False)
        cursor.execute(
            "CREATE ROLE hookstride_auth_schema_writer NOLOGIN NOSUPERUSER "
            "NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS"
        )
    try:
        with connection.cursor() as cursor:
            cursor.execute("GRANT USAGE ON SCHEMA public TO hookstride_auth_schema_writer")
            cursor.execute(
                "GRANT SELECT(id,role),UPDATE(role) ON public.controlplane_accountmembership "
                "TO hookstride_auth_schema_writer"
            )
            cursor.execute(
                "CREATE TEMP TABLE security_workspacesamlbinding "
                "(membership_id uuid, invalidated_at timestamptz)"
            )
            cursor.execute(
                "INSERT INTO pg_temp.security_workspacesamlbinding VALUES (%s,NULL)", [member.pk]
            )
            cursor.execute(
                "GRANT SELECT,UPDATE ON pg_temp.security_workspacesamlbinding "
                "TO hookstride_auth_schema_writer"
            )

        def update_with_hostile_path():
            with transaction.atomic(), connection.cursor() as cursor:
                cursor.execute("SET LOCAL ROLE hookstride_auth_schema_writer")
                cursor.execute("SET LOCAL search_path TO pg_temp, public")
                cursor.execute(
                    "UPDATE public.controlplane_accountmembership SET role='viewer' WHERE id=%s",
                    [member.pk],
                )

        # Security INVOKER must not grant a role missing the exact real table privilege.
        try:
            update_with_hostile_path()
        except ProgrammingError as error:
            assert getattr(error.__cause__, "sqlstate", None) == "42501", str(error)
        else:
            raise AssertionError("Revocation trigger used shadow table or widened role")
        assert Member.objects.get(pk=member.pk).role == "developer"
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT invalidated_at FROM public.security_workspacesamlbinding WHERE id=%s",
                [binding.pk],
            )
            assert cursor.fetchone() == (None,)
        with connection.cursor() as cursor:
            cursor.execute(
                "GRANT SELECT(membership_id,invalidated_at),UPDATE(invalidated_at) "
                "ON public.security_workspacesamlbinding TO hookstride_auth_schema_writer"
            )
        update_with_hostile_path()
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT invalidated_at FROM public.security_workspacesamlbinding WHERE id=%s",
                [binding.pk],
            )
            invalidated = cursor.fetchone()[0]
            assert invalidated is not None
            cursor.execute(
                "SELECT invalidated_at FROM pg_temp.security_workspacesamlbinding"
            )
            assert cursor.fetchone() == (None,)
        return invalidated
    finally:
        with connection.cursor() as cursor:
            cursor.execute("DROP TABLE IF EXISTS pg_temp.security_workspacesamlbinding")
            cursor.execute("DROP OWNED BY hookstride_auth_schema_writer")
            cursor.execute("DROP ROLE hookstride_auth_schema_writer")


def run():
    history = os.environ["AUTH_SCHEMA_CI_HISTORY"]
    assert history in {"main", "dev"}
    connection.ensure_connection()
    assert connection.vendor == "postgresql" and connection.pg_version == 180007
    assert connection.settings_dict["HOST"] == "127.0.0.1"
    assert str(connection.settings_dict["PORT"]) == "55432"
    assert connection.settings_dict["NAME"] == f"hookstride_auth_{history}"
    assert not MigrationRecorder(connection).has_table()
    executor = MigrationExecutor(connection)
    leafs = executor.loader.graph.leaf_nodes()
    assert [leaf for leaf in leafs if leaf[0] == CP] == [FINAL]
    assert [leaf for leaf in leafs if leaf[0] == SEC] == [SEC_FINAL]
    assert [leaf for leaf in leafs if leaf[0] == BILL] == [BILL_DEV]
    others = [leaf for leaf in leafs if leaf[0] not in {CP, SEC, BILL}]
    initial = others + (
        [MAIN, BILL_MAIN] if history == "main" else [PAID, BILL_DEV, SEC_PAID]
    )
    executor.migrate(initial)
    old = executor.loader.project_state(initial).apps
    User = old.get_model("auth", "User")
    OldAccount = old.get_model("webhooks", "Account")
    OldMember = old.get_model(CP, "AccountMembership")
    OldToken = old.get_model(CP, "ControlToken")
    user = User.objects.create(username=f"fixture-{history}")
    account = OldAccount.objects.create(name="Fixture", slug=f"fixture-{history}")
    member = OldMember.objects.create(account_id=account.pk, user_id=user.pk, role="developer")
    Project = old.get_model("webhooks", "Project")
    OldSubscription = old.get_model(CP, "ProjectSubscription")
    project = Project.objects.create(account_id=account.pk, name="Fixture", slug="fixture")
    subscription = OldSubscription.objects.create(
        project_id=project.pk, provider="direct", plan_code="team", status="active",
        current_period_end=timezone.now() + timedelta(days=1),
    )
    original_epoch = None
    if history == "dev":
        original_epoch = old.get_model(CP, "ProjectSubscriptionSecurityEpoch").objects.get(
            subscription_id=subscription.pk,
        ).epoch
    legacy, legacy_raw = fixture_token(OldToken, user)
    prior_identity = None
    prior_saml = None
    if history == "dev":
        prior_identity = old.get_model(CP, "UserPublicIdentity").objects.create(user_id=user.pk)
        prior_saml = create_synthetic_saml(old, user, account, member)
    applied = MigrationRecorder(connection).applied_migrations()
    assert FINAL not in applied and LEGACY_DEFAULTS not in applied and AUTH_JOIN not in applied
    assert (PAID in applied) == (history == "dev")
    assert (SEC_PAID in applied) == (history == "dev")
    assert (DEV in applied) == (history == "dev")
    assert (SEC_DEV in applied) == (history == "dev")

    executor = MigrationExecutor(connection)
    executor.migrate(leafs)
    new = executor.loader.project_state(leafs).apps
    applied = MigrationRecorder(connection).applied_migrations()
    assert {MAIN, DEV, LEGACY_DEFAULTS, AUTH_JOIN, PAID, FINAL, BILL_DEV,
            SEC_DEV, SEC_HARDENED, SEC_PAID, SEC_FINAL} <= set(applied)
    Epoch = new.get_model(CP, "ProjectSubscriptionSecurityEpoch")
    epoch = Epoch.objects.get(subscription_id=subscription.pk).epoch
    if original_epoch:
        assert epoch == original_epoch
    assert paid_security_subscription(account.pk, {"team"}).security_entitlement_epoch == epoch
    assert paid_security_subscription(uuid.uuid4(), {"team"}) is None
    Identity = new.get_model(CP, "UserPublicIdentity")
    identity = Identity.objects.get(user_id=user.pk)
    if prior_identity:
        assert identity.public_id == prior_identity.public_id
    assert_legacy_auth(legacy_raw, user.pk)
    assert new.get_model(CP, "ControlToken").objects.get(pk=legacy.pk).login_method is None
    # Previous runtime inserts omit the future login_method column.
    second, second_raw = fixture_token(OldToken, user)
    assert_legacy_auth(second_raw, user.pk)
    assert new.get_model(CP, "ControlToken").objects.get(pk=second.pk).login_method is None
    assert not new.get_model(BILL, "WorkspaceEnterpriseContract").objects.exists()

    # Exact older SQL column list omits the later optional MFA and login-method fields.
    prefix = uuid.uuid4().hex[:16]
    raw_old = f"whrctl_{prefix}_synthetic-old-sql-only"
    with connection.cursor() as cursor:
        cursor.execute(
            """INSERT INTO controlplane_controltoken
               (id,user_id,name,prefix,token_hash,last_four,is_active,expires_at,created_at)
               VALUES (%s,%s,%s,%s,%s,%s,true,%s,%s)""",
            [uuid.uuid4(), user.pk, "Dashboard session", prefix,
             hashlib.sha256(raw_old.encode()).hexdigest(), raw_old[-4:],
             timezone.now() + timedelta(hours=1), timezone.now()],
        )
        cursor.execute(
            """SELECT table_name,column_name,column_default
               FROM information_schema.columns WHERE table_schema=current_schema()
               AND table_name IN ('controlplane_controltoken','controlplane_usermfa',
                                 'controlplane_billingrecord')"""
        )
        defaults = {(table, column): value for table, column, value in cursor.fetchall()}
    assert "false" in defaults[("controlplane_controltoken", "dashboard_without_mfa")]
    assert "false" in defaults[("controlplane_usermfa", "enrollment_deferred")]
    assert "calendar_month" in defaults[("controlplane_billingrecord", "team_allowance_window")]
    assert "''" in defaults[("controlplane_billingrecord", "provider_status")]
    assert "''" in defaults[("controlplane_billingrecord", "unissued_checkout_identity")]
    assert_legacy_auth(raw_old, user.pk)

    if prior_saml:
        config, binding, saml, raw = prior_saml
        assert new.get_model(SEC, "WorkspaceSAMLConfiguration").objects.get(
            pk=config.pk,
        ).revision == config.revision
        assert new.get_model(SEC, "WorkspaceSAMLSession").objects.filter(token_id=saml.pk).exists()
    else:
        config, binding, saml, raw = create_synthetic_saml(new, user, account, member)
    assert config.enterprise_contract_id is None
    assert config.team_subscription_id is None and config.team_subscription_epoch is None
    assert saml_contract(config) is None
    Config = new.get_model(SEC, "WorkspaceSAMLConfiguration")
    try:
        with transaction.atomic():
            Config.objects.filter(pk=config.pk).update(team_subscription_id=subscription.pk)
    except IntegrityError:
        pass
    else:
        raise AssertionError("Partial security authority binding accepted")
    Config.objects.filter(pk=config.pk).update(
        team_subscription_id=subscription.pk, team_subscription_epoch=epoch,
    )
    bound = Config.objects.get(pk=config.pk)
    assert saml_contract(bound).team_subscription_id == subscription.pk
    # Ordinary old-writer status edits trigger epoch rotation; reactivation
    # cannot resurrect a previously bound IdP or token.
    OldSubscription.objects.filter(pk=subscription.pk).update(status="cancelled")
    assert Epoch.objects.get(subscription_id=subscription.pk).epoch != epoch
    assert saml_contract(bound) is None
    OldSubscription.objects.filter(pk=subscription.pk).update(status="active")
    assert paid_security_subscription(account.pk, {"team"}) is not None
    assert saml_contract(bound) is None
    # Old ORM insertion after migration also creates exact new authority.
    other = Project.objects.create(account_id=account.pk, name="Other", slug="other")
    later = OldSubscription.objects.create(
        project_id=other.pk, provider="direct", plan_code="flex", status="active",
    )
    assert Epoch.objects.filter(subscription_id=later.pk).exists()
    assert paid_security_subscription(account.pk, {"flex"}).pk == later.pk
    assert saml_contract(bound) is None
    assert_denied(raw)
    # Even a whrctl token with a correct digest must deny a SAML-labelled row.
    _, malformed = fixture_token(new.get_model(CP, "ControlToken"), user, method="saml")
    assert_denied(malformed)
    assert_denied(raw.replace("whrsam_", "whrctl_", 1))
    assert_legacy_auth(legacy_raw, user.pk)

    # A restricted invoker with hostile search_path cannot evade the real binding guard.
    invalidated = assert_restricted_revocation_scope(member, binding, new)
    Binding = new.get_model(SEC, "WorkspaceSAMLBinding")
    OldMember.objects.filter(pk=member.pk).update(role="developer")
    assert Binding.objects.get(pk=binding.pk).invalidated_at == invalidated
    assert_denied(raw)
    # The forward security fence also refuses downgrade to the unqualified trigger.
    try:
        MigrationExecutor(connection).migrate([SEC_DEV])
    except IrreversibleError:
        pass
    else:
        raise AssertionError("Unsafe historic revocation behavior restored")
    assert SEC_HARDENED in MigrationRecorder(connection).applied_migrations()
    # A sibling empty join or paid field may have unapplied before the
    # irreversible hardening refusal; restore reviewed leafs for later checks.
    MigrationExecutor(connection).migrate(leafs)

    try:
        with transaction.atomic():
            new.get_model(SEC, "WorkspaceSAMLConfiguration").objects.filter(pk=config.pk).update(
                contract_expires_at=timezone.now() + timedelta(days=1),
            )
    except IntegrityError:
        pass
    else:
        raise AssertionError("Retired legacy pilot grant accepted")

    # Existing runtime can still delete an ordinary empty user after schema expansion.
    spare = User.objects.create(username="old-empty-user")
    spare_id = spare.pk
    Identity.objects.create(user_id=spare_id)
    spare.delete()
    assert not Identity.objects.filter(user_id=spare_id).exists()

    # Identity assignment is deliberately irreversible; never drop identifiers.
    executor = MigrationExecutor(connection)
    target = (CP, "0015_saml_login_method")
    plan = executor.migration_plan([target])
    assert (DEV, True) in [((m.app_label, m.name), back) for m, back in plan]
    try:
        executor.migrate([target], plan=plan)
    except IrreversibleError:
        pass
    else:
        raise AssertionError("Assigned public identity rollback unexpectedly succeeded")
    assert Identity.objects.get(user_id=user.pk).public_id == identity.public_id
    assert DEV in MigrationRecorder(connection).applied_migrations()
    # An empty join may have unapplied; restore it without changing assigned identity.
    MigrationExecutor(connection).migrate(leafs)
    assert Identity.objects.get(user_id=user.pk).public_id == identity.public_id

    # Schema only: no SAML start, ACS, discovery, completion or owner configuration.
    for path in (
        "/control/v2/auth/saml/discover/",
        f"/control/v2/auth/saml/{account.pk}/start/",
        f"/control/v2/auth/saml/{account.pk}/acs/",
        "/control/v2/auth/saml/complete/",
        f"/control/v2/workspaces/{account.pk}/saml/",
    ):
        try:
            resolve(path)
        except Resolver404:
            pass
        else:
            raise AssertionError(f"Dormant schema unexpectedly mounted {path}")
    # The current runtime issuance signature and family have not changed.
    ordinary, ordinary_raw = ControlToken.issue(
        user=get_user_model().objects.get(pk=user.pk),
        name="Dashboard session", expires_at=timezone.now() + timedelta(hours=1),
    )
    assert ordinary_raw.startswith("whrctl_") and ordinary.login_method is None
    assert_legacy_auth(ordinary_raw, user.pk)
    print(f"PASS: {history} branch auth history")


run()
