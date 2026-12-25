"""Synthetic two-history PostgreSQL upgrade evidence; no live database access."""
import json
import os
import sys
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlsplit


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def main():
    mode = sys.argv[1]
    snapshot = Path(sys.argv[2]).resolve()
    runner_temp = Path(os.environ["RUNNER_TEMP"]).resolve()
    require(mode in ("seed", "verify"), "Unknown fixture step")
    require(snapshot.parent == runner_temp and snapshot.name == "promotion-fixture.json",
            "Fixture snapshot must remain on the ephemeral runner")
    require(os.environ.get("RUNNER_ENVIRONMENT") == "github-hosted",
            "Require GitHub-hosted synthetic database")
    uri = urlsplit(os.environ["DATABASE_URL"])
    require(uri.scheme == "postgresql" and uri.hostname == "127.0.0.1"
            and uri.username == "ci" and uri.path == "/hookstride_promotion_fixture"
            and uri.password == "disposable-release2-promotion-fixture"
            and uri.port and not uri.query and not uri.fragment,
            "Refusing a database outside the disposable PostgreSQL fixture")

    import django
    django.setup()
    from django.db import IntegrityError, connection, transaction
    from django.db.migrations.executor import MigrationExecutor

    from apps.alerts.models import FailureAlertRateWindow
    from apps.ingress.models import EventRoute, IncomingSource
    from apps.ingress.route_conditions import condition_signature
    from apps.webhooks.models import Account, Endpoint, Event, Project

    require(connection.vendor == "postgresql" and connection.settings_dict["HOST"] == "127.0.0.1"
            and connection.settings_dict["NAME"] == "hookstride_promotion_fixture"
            and connection.settings_dict["USER"] == "ci"
            and str(connection.settings_dict["PORT"]) == str(uri.port)
            and not any(key.startswith("PG") for key in os.environ),
            "Unexpected connection settings for synthetic PostgreSQL")
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT current_database(), current_user, current_setting('server_version_num')::int, "
            "rolsuper, rolcreaterole FROM pg_roles WHERE rolname=current_user"
        )
        database, role, version, superuser, createrole = cursor.fetchone()
        require(database == "hookstride_promotion_fixture" and role == "ci"
                and version >= 180000 and version < 190000 and not superuser and not createrole,
                "Unexpected synthetic database or role")

    conditions = {"mode": "all", "rules": [{"path": "order.id", "op": "exists"}]}
    if mode == "seed":
        require(not Account.objects.exists(), "Refusing nonempty fixture")
        with transaction.atomic():
            for slug in ("alpha", "beta"):
                account = Account.objects.create(name=f"Fixture {slug}", slug=f"fixture-{slug}")
                project = Project.objects.create(account=account, name="Fixture", slug="fixture")
                endpoint = Endpoint.objects.create(
                    project=project, name="Receiver", url="https://example.invalid/hook",
                    signing_secret="synthetic-destination-key",
                )
                source = IncomingSource.objects.create(
                    project=project, name="Source", provider="custom", routing="rules",
                    signing_secret="synthetic-inbound-key",
                )
                # Use ORM bulk insert for independent tests of the historical database
                # fence, not runtime paid-plan authorization or source activation.
                EventRoute.objects.bulk_create([
                    EventRoute(source=source, endpoint=endpoint, event_pattern="order.*"),
                    EventRoute(source=source, endpoint=endpoint, event_pattern="",
                               condition_pattern="order.created", conditions=conditions,
                               condition_signature=condition_signature(conditions)),
                ])
                FailureAlertRateWindow.objects.create(
                    project=project, window_start=datetime(2026, 11, 1, tzinfo=UTC),
                    test_email_count=3 if slug == "alpha" else 7, reserved_count=5,
                )
                Event.objects.create(
                    endpoint=endpoint, event_type="fixture.retained", payload={"synthetic": slug},
                    status="delivered", idempotency_key=f"fixture-{slug}",
                )

    def negative_route_constraints():
        typed = EventRoute.objects.get(
            source__project__account__slug="fixture-alpha", condition_pattern="order.created")
        values = dict(
            source_id=typed.source_id, endpoint_id=typed.endpoint_id,
            event_pattern="", condition_pattern=typed.condition_pattern,
            conditions=typed.conditions, condition_signature=typed.condition_signature,
        )
        for expected, kwargs in (
            ("uniq_ing_route_selector", values),
            ("ing_condition_legacy_safe", {**values, "event_pattern": "*"}),
        ):
            try:
                with transaction.atomic():
                    EventRoute.objects.bulk_create([EventRoute(**kwargs)])
            except IntegrityError as exc:
                require(exc.__cause__.diag.constraint_name == expected,
                        "Wrong database constraint rejected the fixture")
            else:
                raise RuntimeError("Typed-route database fence failed")

    negative_route_constraints()
    for source in IncomingSource.objects.all():
        require(source.get_signing_secret() == "synthetic-inbound-key",
                "Inbound signing credential could not be recovered")
    for endpoint in Endpoint.objects.all():
        require(endpoint.signing_secret == "synthetic-destination-key",
                "Destination signing credential could not be recovered")

    def rows(model, fields):
        return list(model.objects.order_by("pk").values(*fields))

    result = {
        "accounts": rows(Account, ["id", "slug"]),
        "projects": rows(Project, ["id", "account_id", "slug"]),
        "endpoints": rows(Endpoint, ["id", "project_id", "signing_secret_ciphertext"]),
        "sources": rows(IncomingSource, ["id", "project_id", "signing_secret"]),
        "routes": rows(EventRoute, [
            "id", "source_id", "endpoint_id", "event_pattern", "match_path", "match_value",
            "conditions", "condition_pattern", "condition_signature", "is_active",
        ]),
        "alert_windows": rows(FailureAlertRateWindow, [
            "id", "project_id", "window_start", "test_email_count", "reserved_count",
        ]),
        "events": rows(Event, ["id", "endpoint_id", "payload", "status", "idempotency_key"]),
    }
    require(len(result["accounts"]) == len(result["projects"]) == len(result["endpoints"])
            == len(result["sources"]) == len(result["alert_windows"]) == len(result["events"]) == 2
            and len(result["routes"]) == 4, "Unexpected fixture scope or cardinality")
    result = json.loads(json.dumps(result, sort_keys=True, default=str))
    executor = MigrationExecutor(connection)
    executor.loader.check_consistent_history(connection)
    require(not executor.loader.detect_conflicts(), "Migration graph still has multiple leaves")
    require(not executor.migration_plan(executor.loader.graph.leaf_nodes()),
            "Pending migrations remain")
    history = sorted([list(key) for key in executor.loader.applied_migrations])
    if mode == "seed":
        # Only synthetic records are ever written and the file is never uploaded.
        snapshot.write_text(json.dumps({"rows": result, "history": history}), encoding="utf-8")
    else:
        baseline = json.loads(snapshot.read_text(encoding="utf-8"))
        require(result == baseline["rows"], "Existing synthetic records changed")
        require(set(map(tuple, baseline["history"])) <= set(map(tuple, history)),
                "Previously applied migration identities disappeared")
        require(executor.loader.graph.leaf_nodes("ingress") == [
                    ("ingress", "0019_join_legacy_defaults_and_testing_histories")],
                "Ingress histories did not converge")
        require(("alerts", "0016_reconcile_production_email_counter") in map(tuple, history),
                "Production alert counter history not retained")
        require(executor.loader.graph.leaf_nodes("controlplane") == [
                    ("controlplane", "0017_join_legacy_defaults_and_login_histories")],
                "Legacy and login migration histories did not converge")
        require(executor.loader.graph.leaf_nodes("webhooks") == [
                    ("webhooks", "0027_join_legacy_defaults_and_scoped_keys")],
                "Legacy and resource-key migration histories did not converge")
        require(executor.loader.graph.leaf_nodes("alerts") == [
                    ("alerts", "0017_legacy_overlap_defaults")],
                "Legacy alert defaults missing")
    print(f"PASS {mode}: two tenants, four routes, signing keys, alert counts, "
          f"retained events, exact constraints, {len(history)} applied identities")


if __name__ == "__main__":
    main()
