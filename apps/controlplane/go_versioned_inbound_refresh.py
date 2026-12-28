"""Publish exact committed managed inbound authority via a distinct TLS role."""
from django.db import connection

from apps.billing.go_escrow import GoEscrowConflict
from apps.ingress.verification import valid_match_path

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
                """SELECT r.id,r.project_id,r.provider,r.go_managed,r.routing,r.reference_path,
                          hookstride_data.versioned_chargeable_inbound_provider(r.provider)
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
        for source, project, provider, managed, routing, reference, supported in page:
            shape = (
                (routing == "rules" and not reference)
                or (routing == "reference" and provider == "custom" and managed
                    and (not reference or (len(reference) <= 160 and valid_match_path(reference))))
            )
            if not supported or (provider != "shopify" and not managed) or not shape:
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
