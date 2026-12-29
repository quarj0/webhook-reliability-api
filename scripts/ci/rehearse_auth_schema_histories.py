"""Disposable PostgreSQL auth history overlap; never a deployment command."""

import hashlib
import inspect
import os
import sys
import uuid
from datetime import timedelta
from io import StringIO
from pathlib import Path

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import IntegrityError, ProgrammingError, connection, transaction
from django.db.migrations.exceptions import IrreversibleError
from django.db.migrations.executor import MigrationExecutor
from django.db.migrations.recorder import MigrationRecorder
from django.urls import Resolver404, resolve
from django.utils import timezone
from psycopg import sql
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
PAID_JOIN = (CP, "0020_join_dormant_auth_paid_security")
CLI_GRANT = (CP, "0018_clidevicegrant")
CLI_FENCE = (CP, "0019_cli_device_revocation_fence")
CLI_DEFAULT = (CP, "0021_clidevice_legacy_writer_default")
LEGACY_ORDER = (CP, "0022_order_legacy_auth_paid")
FINAL = (CP, "0023_join_auth_paid_and_cli_histories")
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
    raise AssertionError("Dormant scoped token was accepted as global authority")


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
            # Main rehearsal has the actual legacy RLS flags. Give the
            # disposable invoker visibility only to its one synthetic source
            # membership so a zero-row UPDATE cannot falsely prove a trigger.
            cursor.execute(
                sql.SQL(
                    "CREATE POLICY hookstride_fixture_exact_auth_member "
                    "ON public.controlplane_accountmembership TO hookstride_auth_schema_writer "
                    "USING (id = {}::uuid) WITH CHECK (id = {}::uuid)"
                ).format(sql.Literal(member.pk), sql.Literal(member.pk))
            )
            cursor.execute(
                "GRANT SELECT(id,role),UPDATE(role) ON public.controlplane_accountmembership "
                "TO hookstride_auth_schema_writer"
            )
            # CLI revocation is a separate invoker trigger on the same
            # membership row; allow only its exact read/update columns so
            # this fixture still isolates the SAML search-path behavior.
            cursor.execute(
                "GRANT SELECT(membership_id,denied_at),UPDATE(denied_at) "
                "ON public.controlplane_clidevicegrant TO hookstride_auth_schema_writer"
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
                assert cursor.rowcount == 1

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
            cursor.execute(
                "DROP POLICY IF EXISTS hookstride_fixture_exact_auth_member "
                "ON public.controlplane_accountmembership"
            )
            cursor.execute("DROP OWNED BY hookstride_auth_schema_writer")
            cursor.execute("DROP ROLE hookstride_auth_schema_writer")


def run_reviewed_main_expansion(executor, leafs):
    from apps.controlplane.management.commands import production_expand_schema as command
    from scripts.ops.production_forward_manifest import canonical

    # This is a disposable hosted fixture only, not a live owner proof.
    assert os.getenv("RUNNER_ENVIRONMENT") == "github-hosted"
    with connection.cursor() as cursor:
        cursor.execute(
            "CREATE ROLE hookstride_backup LOGIN NOINHERIT NOSUPERUSER "
            "NOCREATEDB NOCREATEROLE NOREPLICATION BYPASSRLS"
        )
        cursor.execute("GRANT USAGE ON SCHEMA public TO hookstride_backup")
        cursor.execute("GRANT SELECT ON ALL TABLES IN SCHEMA public TO hookstride_backup")
        cursor.execute(
            "ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT ON TABLES TO hookstride_backup"
        )
        cursor.execute("GRANT SELECT ON ALL SEQUENCES IN SCHEMA public TO hookstride_backup")
        cursor.execute(
            "ALTER DEFAULT PRIVILEGES IN SCHEMA public "
            "GRANT SELECT ON SEQUENCES TO hookstride_backup"
        )
        for table in command.REVIEWED_LEGACY_RLS:
            cursor.execute(f'ALTER TABLE public."{table}" ENABLE ROW LEVEL SECURITY')
        cursor.execute(
            "CREATE ROLE hookstride_auth_untrusted NOLOGIN NOINHERIT NOSUPERUSER "
            "NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS"
        )
        cursor.execute(
            "GRANT pg_read_all_data TO hookstride_auth_untrusted WITH INHERIT FALSE, SET TRUE"
        )

    old_ledger = sorted([list(node) for node in MigrationRecorder(connection).applied_migrations()])
    entries = []
    plan = executor.migration_plan(leafs)
    for migration, backwards in plan:
        assert not backwards
        source = Path(inspect.getfile(type(migration))).read_bytes()
        entries.append({
            "app": migration.app_label, "name": migration.name,
            "blob_sha": hashlib.sha1(
                b"blob " + str(len(source)).encode() + b"\0" + source, usedforsecurity=False,
            ).hexdigest(),
            "source_sha256": hashlib.sha256(source).hexdigest(),
            "operations": [type(operation).__name__ for operation in migration.operations],
        })
    assert len(entries) == 48, [(item["app"], item["name"]) for item in entries]
    manifest = {
        "schema_version": 1,
        "old_revision": "43c3416890c01cb631b34c3351e6a2b429f87fd6",
        "candidate_revision": os.environ["GITHUB_SHA"],
        "database": connection.settings_dict["NAME"],
        "compatibility_proof_sha256": hashlib.sha256(b"disposable auth fixture only").hexdigest(),
        "migrations": entries,
    }
    # Use the real installed host parser protocol against actual candidate
    # read-only, apply and empty-plan reports, without touching a live host.
    sys.path.insert(0, str(Path("scripts/ops").resolve()))
    from production_deploy_private import _expansion_report

    def report(*, approval=None):
        out = StringIO()
        kwargs = {"expected_database": manifest["database"],
                  "reviewed_forward_manifest": canonical(manifest), "stdout": out, "no_color": True}
        if approval is not None:
            kwargs["apply_plan"] = approval
        call_command("production_expand_schema", **kwargs)
        return _expansion_report(out.getvalue(), manifest["database"],
                                 applied=approval is not None, reviewed_manifest=manifest)

    try:
        report()
    except CommandError as error:
        assert "Untrusted role can assume" in str(error), str(error)
    else:
        raise AssertionError("NOINHERIT broad data membership accepted")
    with connection.cursor() as cursor:
        cursor.execute("REVOKE pg_read_all_data FROM hookstride_auth_untrusted")

    entry = next(item for item in entries if item["app"] == "destinations")
    original_sha = entry["source_sha256"]
    entry["source_sha256"] = "f" * 64
    try:
        report()
    except CommandError as error:
        assert "dashboard migration identity differs" in str(error), str(error)
    else:
        raise AssertionError("Unknown dashboard migration accepted")
    entry["source_sha256"] = original_sha

    before = report()
    assert before["migrations"] == [[item["app"], item["name"]] for item in entries]
    applied = report(approval=before["plan_sha256"])
    assert applied["migrations"] == before["migrations"]
    assert report()["migrations"] == []
    for table in (*command.AUTH_TABLES, *command.DASHBOARD_TABLES):
        with transaction.atomic(), connection.cursor() as cursor:
            cursor.execute("SET LOCAL ROLE hookstride_backup")
            cursor.execute(f'SELECT count(*) FROM public."{table}"')
            assert cursor.fetchone()[0] >= 0
        for role, statement in (
            ("hookstride_auth_untrusted", f'SELECT count(*) FROM public."{table}"'),
            ("hookstride_backup", f'DELETE FROM public."{table}" WHERE false'),
        ):
            try:
                with transaction.atomic(), connection.cursor() as cursor:
                    cursor.execute(f"SET LOCAL ROLE {role}")
                    cursor.execute(statement)
            except ProgrammingError as error:
                assert getattr(error.__cause__, "sqlstate", None) == "42501", str(error)
            else:
                raise AssertionError("Unexpected dormant auth table access")
    for table in (*command.AUTH_IDENTITY_TABLES, *command.DASHBOARD_IDENTITY_TABLES):
        sequence = table + "_id_seq"
        with transaction.atomic(), connection.cursor() as cursor:
            cursor.execute("SET LOCAL ROLE hookstride_backup")
            cursor.execute(f'SELECT last_value FROM public."{sequence}"')
            assert cursor.fetchone() is not None
        for role, statement in (
            ("hookstride_auth_untrusted", f'SELECT last_value FROM public."{sequence}"'),
            ("hookstride_backup", f"SELECT nextval('public.{sequence}')"),
        ):
            try:
                with transaction.atomic(), connection.cursor() as cursor:
                    cursor.execute(f"SET LOCAL ROLE {role}")
                    cursor.execute(statement)
            except ProgrammingError as error:
                assert getattr(error.__cause__, "sqlstate", None) == "42501", str(error)
            else:
                raise AssertionError("Unexpected dormant auth sequence access")
    with connection.cursor() as cursor:
        cursor.execute(
            "GRANT SELECT ON public.controlplane_clidevicegrant TO hookstride_auth_untrusted"
        )
    try:
        report()
    except CommandError as error:
        assert "ACL differs" in str(error), str(error)
    else:
        raise AssertionError("Unexpected dormant auth relation grant accepted")
    with connection.cursor() as cursor:
        cursor.execute(
            "REVOKE SELECT ON public.controlplane_clidevicegrant FROM hookstride_auth_untrusted"
        )
        cursor.execute("DROP ROLE hookstride_auth_untrusted")
        cursor.execute(
            "ALTER TABLE public.controlplane_controltoken ALTER COLUMN purpose DROP DEFAULT"
        )
    try:
        report()
    except CommandError as error:
        assert "legacy DB default differs" in str(error), str(error)
    else:
        raise AssertionError("Old-writer default drift accepted")
    with connection.cursor() as cursor:
        cursor.execute(
            "ALTER TABLE public.controlplane_controltoken ALTER COLUMN purpose SET DEFAULT ''"
        )
    assert report()["migrations"] == []
    with connection.cursor() as cursor:
        cursor.execute("ALTER TABLE public.destinations_studiodraft DISABLE ROW LEVEL SECURITY")
    try:
        report()
    except CommandError as error:
        assert "RLS profile differs" in str(error), str(error)
    else:
        raise AssertionError("Dormant Studio RLS drift accepted")
    with connection.cursor() as cursor:
        cursor.execute("ALTER TABLE public.destinations_studiodraft ENABLE ROW LEVEL SECURITY")
        cursor.execute(
            "ALTER TABLE public.support_supportticket ALTER COLUMN transcript_shared DROP DEFAULT"
        )
    try:
        report()
    except CommandError as error:
        assert "legacy DB default differs" in str(error), str(error)
    else:
        raise AssertionError("Dormant dashboard old-writer default drift accepted")
    with connection.cursor() as cursor:
        cursor.execute(
            "ALTER TABLE public.support_supportticket "
            "ALTER COLUMN transcript_shared SET DEFAULT true"
        )
    assert report()["migrations"] == []
    for corrupt, restore in (
        ("ALTER TABLE public.webhooks_event RENAME COLUMN payload TO fixture_missing_payload",
         "ALTER TABLE public.webhooks_event RENAME COLUMN fixture_missing_payload TO payload"),
        ("ALTER TABLE public.webhooks_event ALTER COLUMN payload SET STORAGE EXTERNAL",
         "ALTER TABLE public.webhooks_event ALTER COLUMN payload SET STORAGE EXTENDED"),
        ("ALTER TABLE public.webhooks_event ALTER COLUMN payload SET COMPRESSION pglz",
         "ALTER TABLE public.webhooks_event ALTER COLUMN payload SET COMPRESSION lz4"),
    ):
        with connection.cursor() as cursor:
            cursor.execute(corrupt)
        try:
            report()
        except CommandError as error:
            assert "payload compression differs" in str(error), str(error)
        else:
            raise AssertionError("Dormant payload catalog drift accepted")
        with connection.cursor() as cursor:
            cursor.execute(restore)
        assert report()["migrations"] == []
    post_ledger = sorted(list(node) for node in MigrationRecorder(connection).applied_migrations())
    assert len(post_ledger) == len(old_ledger) + len(entries)
    print("REVIEWED_DORMANT_DASHBOARD_FIXTURE=" + canonical({
        "old_revision": manifest["old_revision"],
        "candidate_revision": manifest["candidate_revision"],
        "old_applied_count": len(old_ledger),
        "old_applied_sha256": hashlib.sha256(canonical(old_ledger).encode()).hexdigest(),
        "post_applied_count": len(post_ledger),
        "post_applied_sha256": hashlib.sha256(canonical(post_ledger).encode()).hexdigest(),
        "ordered_migrations": entries,
        "fixture_only_plan_sha256": before["plan_sha256"],
    }))
    print("PASS exact auth controller plan/apply/empty, old-writer default and backup ACL")
    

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
    assert [leaf for leaf in leafs if leaf[0] == BILL] == [(BILL, '0008_portaldomainterm')]
    others = [leaf for leaf in leafs if leaf[0] not in {
        CP, SEC, BILL, "webhooks", "ingress", "alerts", "support", "destinations",
    }]
    initial = others + (
        [
            MAIN, BILL_MAIN,
            ("webhooks", "0027_join_legacy_defaults_and_scoped_keys"),
            ("ingress", "0020_join_source_defaults_and_legacy_histories"),
            ("alerts", "0016_reconcile_production_email_counter"),
            ("support", "0012_support_guest_access"),
        ] if history == "main" else [
            CLI_DEFAULT, (BILL, "0008_portaldomainterm"), SEC_PAID,
            ("webhooks", "0028_project_data_plane_synced_at"),
            ("ingress", "0021_local_session_transport"),
            ("alerts", "0016_recovery_alert_occurrence_generation"),
            ("support", "0014_explicit_human_handoff"),
            ("destinations", "0011_destination_secret_challenge"),
        ]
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
    if history == "main":
        # Future fields must not be necessary for an existing ORM writer.
        OldTicket = old.get_model("support", "SupportTicket")
        OldSession = old.get_model("ingress", "LocalForwardingSession")
        assert "transcript_shared" not in {field.name for field in OldTicket._meta.fields}
        assert "go_preview" not in {field.name for field in OldSession._meta.fields}
        assert "data_plane_synced_at" not in {field.name for field in Project._meta.fields}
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
    if history == "main":
        run_reviewed_main_expansion(executor, leafs)
        executor = MigrationExecutor(connection)
    else:
        executor.migrate(leafs)
    new = executor.loader.project_state(leafs).apps
    applied = MigrationRecorder(connection).applied_migrations()
    assert {MAIN, DEV, LEGACY_DEFAULTS, AUTH_JOIN, PAID, PAID_JOIN, CLI_GRANT,
            CLI_FENCE, CLI_DEFAULT, LEGACY_ORDER, FINAL, BILL_DEV, SEC_DEV, SEC_HARDENED,
            SEC_PAID, SEC_FINAL} <= set(applied)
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
    assert new.get_model(CP, "ControlToken").objects.get(pk=second.pk).purpose == ""
    assert not new.get_model(BILL, "WorkspaceEnterpriseContract").objects.exists()
    old_project = Project.objects.create(account_id=account.pk, name="Overlap", slug="overlap")
    assert new.get_model("webhooks", "Project").objects.get(
        pk=old_project.pk,
    ).data_plane_synced_at is None
    assert not new.get_model("destinations", "PortalBrand").objects.exists()
    assert not new.get_model("destinations", "StudioDraft").objects.exists()
    if history == "main":
        ticket = OldTicket.objects.create(
            user_id=user.pk, account_id=account.pk, project_id=project.pk,
            email="synthetic@example.invalid", subject="Old writer", description="Fixture only",
            category="technical",
        )
        assert new.get_model("support", "SupportTicket").objects.get(
            pk=ticket.pk,
        ).transcript_shared is True
        OldSource = old.get_model("ingress", "IncomingSource")
        source = OldSource.objects.create(
            project_id=project.pk, name="Fixture", provider="custom",
            signing_secret="synthetic-only",
        )
        session = OldSession.objects.create(
            source_id=source.pk, control_token_id=legacy.pk,
            expires_at=timezone.now() + timedelta(hours=1),
        )
        assert new.get_model("ingress", "LocalForwardingSession").objects.get(
            pk=session.pk,
        ).go_preview is False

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
    assert "\'\'" in defaults[("controlplane_controltoken", "purpose")]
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
    purpose, purpose_raw = fixture_token(new.get_model(CP, "ControlToken"), user)
    new.get_model(CP, "ControlToken").objects.filter(pk=purpose.pk).update(purpose="cli_device")
    assert_denied(purpose_raw)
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
