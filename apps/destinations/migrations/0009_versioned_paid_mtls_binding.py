import django.db.models.deletion
from django.db import migrations, models

BINDING_SQL = """CREATE FUNCTION public.guard_versioned_paid_mtls_binding()
RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog AS $binding$
DECLARE local_project_scope uuid;
BEGIN
 IF TG_OP='UPDATE' THEN
   IF OLD.versioned_activation_digest IS NOT NULL THEN
     IF TG_TABLE_NAME='destinations_endpointmtlscredential' THEN
       IF NEW.endpoint_id IS DISTINCT FROM OLD.endpoint_id
          OR NEW.required_at IS DISTINCT FROM OLD.required_at
          OR (NEW.generation=OLD.generation AND (
            (NEW.certificate_fingerprint,NEW.receiver_url_digest,NEW.valid_from,NEW.valid_until)
             IS DISTINCT FROM (OLD.certificate_fingerprint,OLD.receiver_url_digest,
                               OLD.valid_from,OLD.valid_until)
            OR (NEW.credential_ciphertext IS DISTINCT FROM OLD.credential_ciphertext AND NOT
                (OLD.revoked_at IS NULL AND NEW.revoked_at IS NOT NULL
                 AND NEW.credential_ciphertext=''))
            OR (OLD.revoked_at IS NOT NULL AND NEW.revoked_at IS DISTINCT FROM OLD.revoked_at)))
       THEN RAISE EXCEPTION USING ERRCODE='HSB02',
         MESSAGE='paid mTLS credential generation immutable'; END IF;
     ELSE
       IF (NEW.project_id,NEW.account_id,NEW.environment,NEW.generation,
           NEW.external_digest,NEW.internal_digest,NEW.certificate_fingerprint,
           NEW.certificate_expires_at,NEW.expires_at)
          IS DISTINCT FROM (OLD.project_id,OLD.account_id,OLD.environment,OLD.generation,
           OLD.external_digest,OLD.internal_digest,OLD.certificate_fingerprint,
           OLD.certificate_expires_at,OLD.expires_at)
          OR (OLD.revoked_at IS NOT NULL AND NEW.revoked_at IS DISTINCT FROM OLD.revoked_at)
       THEN RAISE EXCEPTION USING ERRCODE='HSB02',
         MESSAGE='paid mTLS inbound audience immutable'; END IF;
     END IF;
   END IF;
   IF (NEW.versioned_purchase_id,NEW.versioned_activation_digest)
      IS NOT DISTINCT FROM (OLD.versioned_purchase_id,OLD.versioned_activation_digest)
      AND NEW.generation=OLD.generation
   THEN RETURN NEW; END IF;
   -- FK tombstone cannot authorize a replacement purchase. A retired row
   -- keeps its immutable digest for historical audit, never authenticates.
   IF NEW.versioned_purchase_id IS NULL AND OLD.versioned_purchase_id IS NOT NULL
      AND NEW.versioned_activation_digest=OLD.versioned_activation_digest
      AND NEW.generation=OLD.generation THEN RETURN NEW; END IF;
   IF (OLD.versioned_activation_digest IS NOT NULL OR NEW.versioned_activation_digest IS NOT NULL)
      AND (NEW.generation=OLD.generation OR TG_TABLE_NAME='destinations_inboundmtlscredential')
   THEN RAISE EXCEPTION USING ERRCODE='HSB02',
      MESSAGE='paid mTLS credential binding immutable'; END IF;
 END IF;
 IF NEW.versioned_activation_digest IS NULL THEN RETURN NEW; END IF;
 IF NEW.versioned_purchase_id IS NULL THEN
   RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='paid mTLS purchase identity missing';
 END IF;
 IF TG_TABLE_NAME='destinations_endpointmtlscredential' THEN
    SELECT e.project_id INTO local_project_scope FROM public.webhooks_endpoint e
    WHERE e.id=NEW.endpoint_id;
 ELSE
    local_project_scope:=NEW.project_id;
    IF NEW.environment<>'production' OR NOT EXISTS(
       SELECT FROM public.webhooks_project p
       WHERE p.id=NEW.project_id AND p.account_id=NEW.account_id
    ) THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='paid mTLS source scope differs'; END IF;
 END IF;
 PERFORM 1 FROM public.billing_eventplanpurchase purchase
 JOIN public.webhooks_project p ON p.account_id=purchase.workspace_id
 JOIN public.webhooks_account a ON a.id=p.account_id AND a.is_active
 JOIN public.controlplane_billingrecord charge ON charge.id=purchase.record_id
 WHERE purchase.id=NEW.versioned_purchase_id
   AND purchase.activation_digest=NEW.versioned_activation_digest
   AND purchase.plan_code IN('flex','team') AND purchase.activated_at<=clock_timestamp()
   AND (purchase.period_ends_at IS NULL OR purchase.period_ends_at>clock_timestamp())
   AND purchase.revoked_at IS NULL AND purchase.seal_requested_at IS NULL
   AND purchase.activation_review_at IS NULL AND charge.status='succeeded'
   AND p.id=local_project_scope AND p.is_active
   AND p.environment='production'
 FOR SHARE OF purchase,p,a,charge NOWAIT;
 IF NOT FOUND THEN RAISE EXCEPTION USING ERRCODE='HSB02',
   MESSAGE='paid mTLS source authority unavailable'; END IF;
 RETURN NEW;
END;
$binding$;
REVOKE ALL ON FUNCTION public.guard_versioned_paid_mtls_binding() FROM PUBLIC;
CREATE TRIGGER endpoint_versioned_paid_mtls_binding
 BEFORE INSERT OR UPDATE ON public.destinations_endpointmtlscredential
 FOR EACH ROW EXECUTE FUNCTION public.guard_versioned_paid_mtls_binding();
CREATE TRIGGER inbound_versioned_paid_mtls_binding
 BEFORE INSERT OR UPDATE ON public.destinations_inboundmtlscredential
 FOR EACH ROW EXECUTE FUNCTION public.guard_versioned_paid_mtls_binding();
"""
REVERSE_SQL = """
DROP TRIGGER inbound_versioned_paid_mtls_binding ON public.destinations_inboundmtlscredential;
DROP TRIGGER endpoint_versioned_paid_mtls_binding ON public.destinations_endpointmtlscredential;
DROP FUNCTION public.guard_versioned_paid_mtls_binding();"""


def install_binding(apps, schema_editor):
    if schema_editor.connection.vendor == "postgresql":
        schema_editor.execute(BINDING_SQL)


def remove_binding(apps, schema_editor):
    if schema_editor.connection.vendor == "postgresql":
        schema_editor.execute(REVERSE_SQL)


def operations_for(model, constraint):
    return [
        migrations.AddField(
            model_name=model,
            name="versioned_purchase",
            field=models.ForeignKey(
                "billing.EventPlanPurchase", on_delete=django.db.models.deletion.SET_NULL,
                null=True, blank=True, related_name="+",
            ),
        ),
        migrations.AddField(
            model_name=model,
            name="versioned_activation_digest",
            field=models.CharField(max_length=64, null=True, blank=True, editable=False),
        ),
        migrations.RemoveConstraint(model_name=model, name=constraint),
        migrations.AddConstraint(
            model_name=model,
            constraint=models.CheckConstraint(
                condition=(
                    (
                        models.Q(
                            versioned_purchase__isnull=True,
                            versioned_activation_digest__isnull=True,
                        )
                        & (
                            models.Q(
                                paid_subscription__isnull=True, paid_security_epoch__isnull=True,
                            )
                            | models.Q(
                                enterprise_contract__isnull=True, paid_security_epoch__isnull=False,
                            )
                        )
                    )
                    | models.Q(
                        enterprise_contract__isnull=True, paid_subscription__isnull=True,
                        paid_security_epoch__isnull=True, versioned_activation_digest__isnull=False,
                        versioned_activation_digest__regex=r"^[a-f0-9]{64}$",
                    )
                ),
                name=constraint,
            ),
        ),
    ]


class Migration(migrations.Migration):
    dependencies = [
        ("billing", "0011_event_plan_checkout_authority"),
        ("destinations", "0008_join_versioned_replay_paid_mtls"),
    ]

    operations = [
        *operations_for("endpointmtlscredential", "mtls_outbound_authority_binding"),
        *operations_for("inboundmtlscredential", "mtls_inbound_authority_binding"),
        migrations.RunPython(install_binding, remove_binding),
    ]
