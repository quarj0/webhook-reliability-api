"""Read only exact Go mTLS projection state; does not attest a TLS handshake."""

import os
from uuid import UUID

import psycopg
from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from apps.billing.go_escrow import GoEscrowConflict, _target_identity
from apps.destinations.models import EndpointMTLSCredential
from apps.destinations.mtls_credentials import receiver_url_digest
from apps.destinations.mtls_entitlement import authority_filter, mtls_authorities
from apps.webhooks.models import Endpoint, Project


def checked_projection(target, *, workspace, project, destination, generation):
    """Return only a bounded status, never the projected encrypted identity."""
    return target.execute(
        """SELECT (
               d.active AND p.active AND p.config_expires_at>statement_timestamp()
               AND a.outbound_enabled AND a.expires_at>statement_timestamp()
               AND a.worker_login=p.delivery_authority_login
               AND m.mtls_required AND m.mtls_workspace=w.workspace_id
               AND m.mtls_generation=%s
               AND m.mtls_expires_at>statement_timestamp()
               AND m.expires_at>statement_timestamp() AND octet_length(m.config)>0
           ) IS TRUE
           FROM hookstride_data.projects p
           JOIN hookstride_data.workspace_intake_projects w ON w.project_id=p.id
           JOIN hookstride_data.destinations d ON d.project_id=p.id
           JOIN hookstride_data.destination_delivery m
             ON m.project_id=d.project_id AND m.destination_id=d.id
           JOIN hookstride_data.mtls_runtime_authority a
             ON a.project_id=p.id AND a.workspace_id=w.workspace_id
           WHERE w.workspace_id=%s AND p.id=%s AND d.id=%s
             AND p.environment='production' AND d.transport='http'""",
        (generation, workspace, project, destination),
    ).fetchone() == (True,)


class Command(BaseCommand):
    help = "Read the exact development Go outbound mTLS projection without modifying state."

    def add_arguments(self, parser):
        parser.add_argument("--workspace", type=UUID, required=True)
        parser.add_argument("--project", type=UUID, required=True)
        parser.add_argument("--destination", type=UUID, required=True)
        parser.add_argument("--expected-target-id", type=UUID, required=True)

    def handle(self, *args, **opts):
        dsn = os.environ.get("HOOKSTRIDE_DATA_PLANE_SYNC_DATABASE_URL")
        if os.environ.get("HOOKSTRIDE_GO_STAGING_MTLS") != "1" or not dsn:
            raise CommandError("The separately commissioned staging mTLS runtime is unavailable.")
        project = Project.objects.filter(
            pk=opts["project"],
            account_id=opts["workspace"],
            environment=Project.Environment.PRODUCTION,
            is_active=True,
        ).first()
        if project is None:
            raise CommandError("The exact projection is unavailable.")
        authorities = mtls_authorities(project)
        endpoint = Endpoint.objects.filter(
            pk=opts["destination"],
            project_id=project.pk,
            transport=Endpoint.Transport.HTTP,
            is_active=True,
        ).first()
        if not authorities or endpoint is None:
            raise CommandError("The exact projection is unavailable.")
        now = timezone.now()
        credential = EndpointMTLSCredential.objects.filter(
            authority_filter(authorities),
            endpoint_id=endpoint.pk,
            revoked_at__isnull=True,
            required_at__isnull=False,
            receiver_url_digest=receiver_url_digest(endpoint.url),
            valid_from__lte=now,
            valid_until__gt=now,
        ).first()
        if credential is None:
            raise CommandError("The exact projection is unavailable.")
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
                with target.transaction():
                    target.execute("SET TRANSACTION READ ONLY")
                    target.execute("SET LOCAL statement_timeout = '5s'")
                    if not checked_projection(
                        target,
                        workspace=project.account_id,
                        project=project.pk,
                        destination=endpoint.pk,
                        generation=credential.generation,
                    ):
                        raise CommandError("The exact current Go projection is unavailable.")
        except (psycopg.Error, GoEscrowConflict):
            raise CommandError("The exact staging projection could not be verified.") from None
        self.stdout.write("Exact Go projection present; actual receiver TLS delivery not attested.")
