"""Publish exact committed managed inbound authority via a distinct TLS role."""
from django.db import connection

from apps.billing.go_escrow import GoEscrowConflict

PAGE_SIZE = 100


def publish_versioned_workspace_inbound(publisher, workspace_id, target_id, manifest):
    """Refresh supported source projections; never mint or transfer credits."""
    if connection.vendor != "postgresql" or connection.in_atomic_block:
        raise GoEscrowConflict("Versioned inbound publisher requires committed source.")
    after = None
    complete = True
    while True:
        with connection.cursor() as cursor:
            cursor.execute(
                """SELECT r.id,r.project_id,r.provider,r.go_managed,r.routing,r.reference_path
                   FROM public.ingress_incomingsource r JOIN public.webhooks_project p
                     ON p.id=r.project_id
                   JOIN public.webhooks_account a ON a.id=p.account_id
                   WHERE p.account_id=%s AND p.is_active AND p.environment='production'
                     AND a.is_active AND r.is_active AND (%s::uuid IS NULL OR r.id>%s::uuid)
                   ORDER BY r.id LIMIT %s""",
                (workspace_id, after, after, PAGE_SIZE),
            )
            page = cursor.fetchall()
        if not page:
            return complete
        for source, project, provider, managed, routing, reference in page:
            if (
                provider not in {"custom", "shopify", "checkout", "sumsub",
                                 "standard_webhooks", "gitbucket"}
                or (provider != "shopify" and not managed)
                or routing != "rules" or reference
            ):
                # Never claim this provider/route shape has been commissioned.
                complete = False
                continue
            with publisher.transaction():
                publisher.execute("SET LOCAL statement_timeout='5s'")
                result=publisher.execute(
                    "SELECT hookstride_data.publish_versioned_inbound_source(%s,%s,%s,%s)",
                    (target_id, manifest, project, source),
                ).fetchone()
            if result != (True,):
                # A historical duplicate-only refresh returns false.
                complete = False
        after = page[-1][0]
