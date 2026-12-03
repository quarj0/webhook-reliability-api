import json
import os
from uuid import UUID

import psycopg
from django.core.management.base import BaseCommand, CommandError
from django.db import DatabaseError

from apps.controlplane.go_delivery_sync import delivery_config_key
from apps.controlplane.go_history_key import history_key_digest
from apps.controlplane.go_inbound_sync import inbound_config_key
from apps.controlplane.go_project_sync import PROJECT_UNAVAILABLE, ProjectSyncConflict, sync_project
from apps.webhooks.models import Project

MAX_PROJECTS = 200


class Command(BaseCommand):
    help = "Refresh the Go intake configuration for explicitly selected staging projects."

    def add_arguments(self, parser):
        scope = parser.add_mutually_exclusive_group()
        scope.add_argument("--project", type=UUID)
        scope.add_argument("--projects", help="Comma-separated staging project UUIDs")
        parser.add_argument("--enable-delivery", action="store_true")
        parser.add_argument("--allow-idle", action="store_true", help=(
            "Staging reconciliation may succeed with no selected or active project."
        ))

    def handle(self, *args, **options):
        dsn = os.environ.get("HOOKSTRIDE_DATA_PLANE_SYNC_DATABASE_URL", "").strip()
        if not dsn:
            raise CommandError("Set HOOKSTRIDE_DATA_PLANE_SYNC_DATABASE_URL.") from None

        allow_idle = options["allow_idle"]
        empty_scope = options["project"] is None and options["projects"] is None
        if empty_scope:
            if not allow_idle:
                raise CommandError("Specify --project or --projects.")
            if (
                os.environ.get("HOOKSTRIDE_GO_DASHBOARD_READ_TOKEN")
                or os.environ.get("HOOKSTRIDE_GO_DASHBOARD_READ_TOKENS") not in (None, "", "{}")
            ):
                raise CommandError("Clear project history tokens before selecting idle mode.")
            project_ids, history_keys = [], {}
        else:
            project_ids, history_keys = self.project_configuration(
                options["project"], options["projects"],
            )
        try:
            encoded_inbound = os.environ.get("HOOKSTRIDE_GO_INBOUND_CONFIG_KEY", "")
            inbound_key = inbound_config_key(encoded_inbound) if encoded_inbound else None
            key = (
                delivery_config_key(os.environ.get("HOOKSTRIDE_GO_DELIVERY_CONFIG_KEY", ""))
                if options["enable_delivery"] else None
            )
        except ValueError as exc:
            raise CommandError(str(exc)) from None

        failures = []
        refreshed = 0
        password = os.environ.get("HOOKSTRIDE_DATA_PLANE_SYNC_DATABASE_PASSWORD")
        connection_options = {"password": password} if password else {}
        try:
            with psycopg.connect(dsn, connect_timeout=5, **connection_options) as target:
                if empty_scope:
                    try:
                        # An empty registry is healthy only when both schemas are reachable.
                        Project.objects.exists()
                        target.execute(
                            "SELECT id, config_expires_at FROM hookstride_data.projects LIMIT 0"
                        )
                    except (DatabaseError, psycopg.Error):
                        raise CommandError("Go idle configuration database check failed.") from None
                    self.stdout.write("Go configuration reconciled: no selected projects.")
                for project_id in project_ids:
                    try:
                        with target.transaction():
                            result = sync_project(
                                target, project_id, key, history_keys.get(project_id), inbound_key,
                            )
                    except ProjectSyncConflict as exc:
                        failures.append(str(exc))
                        continue
                    except DatabaseError, psycopg.Error:
                        failures.append(
                            "Go configuration sync failed. Check both databases and Go schema."
                        )
                        continue
                    if result.disabled_reason:
                        if allow_idle and result.disabled_reason == PROJECT_UNAVAILABLE:
                            # sync_project has already committed the scoped deactivation.
                            self.stdout.write(
                                f"Go project {project_id} unavailable; left disabled."
                            )
                            continue
                        failures.append(result.disabled_reason)
                        continue
                    refreshed += 1
                    self.stdout.write(
                        f"Refreshed Go intake configuration for {project_id} "
                        f"({len(result.keys)} active keys, {len(result.destinations)} "
                        f"active destinations, {len(result.delivery)} configured for delivery)."
                    )
        except psycopg.Error:
            raise CommandError("Go configuration sync could not connect to the target.") from None
        if failures:
            summary = f"{len(failures)} project refresh(es) failed. {failures[0]}"
            if refreshed == 0:
                raise CommandError(summary)
            self.stderr.write(summary)

    @staticmethod
    def project_configuration(single, multiple):
        legacy_token = os.environ.get("HOOKSTRIDE_GO_DASHBOARD_READ_TOKEN", "")
        if multiple is None:
            try:
                return [single], {
                    single: history_key_digest(legacy_token, single) if legacy_token else None,
                }
            except ValueError as exc:
                raise CommandError(str(exc)) from None
        try:
            projects = [UUID(item.strip()) for item in multiple.split(",")]
        except (AttributeError, ValueError):
            raise CommandError("Specify projects as comma-separated UUIDs.") from None
        if not 0 < len(projects) <= MAX_PROJECTS or len(set(projects)) != len(projects):
            raise CommandError("Specify between 1 and 200 distinct project UUIDs.")

        try:
            raw = json.loads(os.environ.get("HOOKSTRIDE_GO_DASHBOARD_READ_TOKENS") or "{}")
            tokens = {UUID(project): value for project, value in raw.items()}
            if len(tokens) != len(raw):
                raise ValueError
            if legacy_token:
                pilot = UUID(os.environ.get("HOOKSTRIDE_GO_DELIVERY_PROJECT_ID", ""))
                if pilot in projects:
                    if pilot in tokens and tokens[pilot] != legacy_token:
                        raise ValueError
                    tokens[pilot] = legacy_token
            if set(tokens) - set(projects) or len(set(tokens.values())) != len(tokens):
                raise ValueError
            keys = {
                project: history_key_digest(token, project) for project, token in tokens.items()
            }
        except (AttributeError, TypeError, ValueError):
            raise CommandError(
                "Configure a distinct private history token per selected project."
            ) from None
        return projects, keys
