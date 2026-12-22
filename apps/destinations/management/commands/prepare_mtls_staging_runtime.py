"""Record a staged requirement only after an exact dormant Go authority ack."""

import os
from uuid import UUID

import psycopg
from django.core.management.base import BaseCommand, CommandError
from django.db import connection, transaction
from django.utils import timezone
from psycopg import sql

from apps.billing.go_escrow import _lock_target_workspace, _target_identity
from apps.billing.workspace_entitlements import lock_workspace
from apps.controlplane.models import WorkspaceAuditEvent
from apps.destinations.models import EndpointMTLSCredential, ProjectMTLSEntitlement
from apps.destinations.mtls_credentials import receiver_url_digest
from apps.destinations.mtls_entitlement import mtls_contract
from apps.webhooks.models import Endpoint, Project


class Command(BaseCommand):
    help = "Prepare exact staging mTLS runtime scope without unpausing a receiver."

    def add_arguments(self, parser):
        parser.add_argument("--workspace", type=UUID, required=True)
        parser.add_argument("--project", type=UUID, required=True)
        parser.add_argument("--confirm-project", type=UUID, required=True)
        parser.add_argument("--expected-target-id", type=UUID, required=True)
        mode = parser.add_mutually_exclusive_group(required=True)
        mode.add_argument("--inbound", action="store_true")
        mode.add_argument("--destination", type=UUID)
        parser.add_argument("--confirm-destination", type=UUID)

    def handle(self, *args, **opts):
        if (
            opts["project"] != opts["confirm_project"]
            or opts["destination"] != opts["confirm_destination"]
        ):
            raise CommandError("Exact project and destination confirmation required.")
        dsn = os.environ.get("HOOKSTRIDE_DATA_PLANE_SYNC_DATABASE_URL")
        publisher = os.environ.get("HOOKSTRIDE_GO_STAGING_MTLS_PUBLISHER_LOGIN")
        if os.environ.get("HOOKSTRIDE_GO_STAGING_MTLS") != "1" or not dsn or not publisher:
            raise CommandError("Configure the separately approved staging runtime and publisher.")
        password = os.environ.get("HOOKSTRIDE_DATA_PLANE_SYNC_DATABASE_PASSWORD")
        try:
            with psycopg.connect(
                dsn,
                autocommit=True,
                connect_timeout=5,
                **({"password": password} if password else {}),
            ) as target:
                if (
                    target.info.dbname != "hookstride_go_staging"
                    or _target_identity(target) != opts["expected_target_id"]
                ):
                    raise CommandError("The staging target identity does not match.")
                self._prepare(target, publisher, opts)
        except psycopg.Error:
            raise CommandError("The exact staging authority could not be verified.") from None
        self.stdout.write("Staging runtime preparation recorded. Destination remains paused.")

    def _prepare(self, target, publisher, opts, *, worker_login=None):
        # Production callers arrive only through a verified runtime profile.
        with transaction.atomic(durable=True), target.transaction(), target.cursor() as cursor:
            _lock_target_workspace(cursor, opts["workspace"])
            if opts.get("requested_generation") is not None:
                cursor.execute("SET LOCAL lock_timeout = '1s'")
                cursor.execute("SET LOCAL statement_timeout = '2s'")
                if connection.vendor == "postgresql":
                    with connection.cursor() as source_cursor:
                        source_cursor.execute("SET LOCAL lock_timeout = '1s'")
                        source_cursor.execute("SET LOCAL statement_timeout = '2s'")
            lock_workspace(opts["workspace"], require_active=True)
            project = (
                Project.objects.select_for_update()
                .filter(
                    pk=opts["project"],
                    account_id=opts["workspace"],
                    is_active=True,
                    environment=Project.Environment.PRODUCTION,
                    django_admission_epoch__isnull=False,
                )
                .first()
            )
            if project is None:
                raise CommandError("The exact commissioned project is unavailable.")
            now = timezone.now()
            grant = mtls_contract(project, now=now)
            if grant is None:
                raise CommandError("An approved active custom contract is required.")
            cursor.execute(
                """SELECT 1 FROM hookstride_data.mtls_runtime_authority a
                   JOIN hookstride_data.projects p ON p.id=a.project_id
                   JOIN hookstride_data.workspace_intake_projects w ON w.project_id=p.id
                   WHERE a.project_id=%s AND a.workspace_id=%s AND w.workspace_id=a.workspace_id
                   AND a.publisher_login=to_regrole(%s)::oid AND a.expires_at>statement_timestamp()
                   AND p.environment='production' AND p.active
                   AND p.config_expires_at>statement_timestamp()
                   AND a.worker_login=p.delivery_authority_login
                   AND (%s::text IS NULL OR a.worker_login=to_regrole(%s)::oid)
                   AND CASE WHEN %s THEN a.inbound_enabled AND a.listener_login IS NOT NULL
                            AND a.ingress_writer_login IS NOT NULL
                            AND a.listener_login<>a.ingress_writer_login
                            AND a.listener_login<>a.publisher_login
                            AND a.ingress_writer_login<>a.publisher_login
                            ELSE a.outbound_enabled END
                   FOR SHARE OF a,p,w""",
                (
                    project.pk, project.account_id, publisher,
                    worker_login, worker_login, opts["inbound"],
                ),
            )
            if cursor.fetchone() is None:
                raise CommandError("No exact staging operator authority has been commissioned.")
            previous = (
                ProjectMTLSEntitlement.objects.select_for_update().filter(project=project).first()
            )
            if previous and (
                previous.account_id != project.account_id
                or previous.environment != project.environment
            ):
                raise CommandError("Existing mTLS runtime scope does not match the exact project.")
            runtime, _ = ProjectMTLSEntitlement.objects.update_or_create(
                project=project,
                defaults={
                    "account_id": project.account_id,
                    "environment": project.environment,
                    "expires_at": grant.valid_until,
                    "revoked_at": None,
                },
            )
            if opts["inbound"]:
                runtime.runtime_inbound = True
                runtime.save(update_fields=["runtime_inbound"])
                subject = project.pk
            else:
                endpoint = (
                    Endpoint.objects.select_for_update()
                    .filter(
                        pk=opts["destination"],
                        project_id=project.pk,
                        transport=Endpoint.Transport.HTTP,
                        is_active=False,
                    )
                    .first()
                )
                if endpoint is None:
                    raise CommandError("Pause the exact destination before runtime preparation.")
                credential = (
                    EndpointMTLSCredential.objects.select_for_update()
                    .filter(
                        endpoint_id=endpoint.pk,
                        enterprise_contract_id=grant.pk,
                        revoked_at__isnull=True,
                        receiver_url_digest=receiver_url_digest(endpoint.url),
                        valid_from__lte=now,
                        valid_until__gt=now,
                    )
                    .first()
                )
                if credential is None:
                    raise CommandError("The paused destination needs a valid prepared credential.")
                if opts.get("requested_generation") is not None and (
                    credential.generation != opts["requested_generation"]
                    or credential.activation_requested_at is None
                    or credential.required_at is not None
                ):
                    raise CommandError("The exact pending credential request changed.")
                cursor.execute(
                    """SELECT 1 FROM hookstride_data.destinations d WHERE d.project_id=%s
                       AND d.id=%s AND d.transport='http' AND NOT d.active
                       AND NOT EXISTS (SELECT 1 FROM hookstride_data.delivery_outbox o
                           WHERE o.scope_project=d.project_id AND o.scope_destination=d.id
                           AND o.lease_token IS NOT NULL AND o.available_at>statement_timestamp())
                       FOR UPDATE OF d""",
                    (project.pk, endpoint.pk),
                )
                if cursor.fetchone() is None:
                    raise CommandError("Wait until Go confirms the receiver is paused and drained.")
                cursor.execute(sql.SQL("SET LOCAL ROLE {}").format(sql.Identifier(publisher)))
                cursor.execute(
                    "SELECT hookstride_data.tombstone_required_mtls_delivery(%s,%s,%s,%s)",
                    (project.pk, project.account_id, endpoint.pk, credential.generation),
                )
                if cursor.fetchone() != (True,):
                    raise CommandError("The required delivery fence was not accepted.")
                cursor.execute("RESET ROLE")
                # The Go marker is committed BEFORE releasing the locked
                # Django destination; an error cannot resurrect ordinary
                # authentication. If Django commit fails, retry safely.
                credential.required_at = credential.required_at or now
                credential.save(update_fields=["required_at"])
                runtime.runtime_outbound = True
                runtime.save(update_fields=["runtime_outbound"])
                subject = endpoint.pk
            WorkspaceAuditEvent.objects.create(
                account_id=project.account_id,
                action="mtls.runtime.prepared",
                subject=str(subject),
                metadata={"environment": project.environment, "inbound": opts["inbound"]},
            )
