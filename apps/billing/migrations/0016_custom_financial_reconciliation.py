"""Require exact target financial reconciliation before settling Custom source history."""

from django.db import migrations


def install(apps, editor):
    if editor.connection.vendor == "postgresql":
        editor.execute("""
        CREATE OR REPLACE FUNCTION public.hookstride_custom_escrow_immutable() RETURNS trigger
        LANGUAGE plpgsql SET search_path=pg_catalog AS $custom$
        DECLARE source_period record;
        BEGIN
            IF TG_OP='DELETE' THEN
                IF OLD.reconciled_at IS NULL THEN
                    RAISE EXCEPTION USING ERRCODE='23514',
                        MESSAGE='Unreconciled Custom source escrow cannot be erased';
                END IF;
                RETURN OLD;
            ELSIF TG_OP='INSERT' THEN
                SELECT * INTO source_period FROM public.billing_customworkspaceperiod
                WHERE id=NEW.period_id AND workspace_id=NEW.workspace_id;
                IF NOT FOUND OR source_period.starts_at IS NOT NULL
                   OR source_period.revoked_at IS NOT NULL
                   OR source_period.activation_review_at IS NOT NULL
                   OR source_period.credit_units<>NEW.units
                   OR source_period.activation_deadline<=clock_timestamp()
                   OR NEW.target_id='00000000-0000-0000-0000-000000000000'::uuid
                   OR NOT EXISTS(SELECT FROM public.billing_customcheckoutquote q
                      JOIN public.billing_customcheckoutpolicy p ON p.id=q.policy_id
                      WHERE q.id=source_period.quote_id AND q.workspace_id=NEW.workspace_id
                        AND q.terms_digest=NEW.terms_digest
                        AND p.runtime_manifest_digest=NEW.runtime_manifest_digest)
                   OR jsonb_typeof(NEW.project_ids)<>'array'
                   OR NEW.prepared_at IS NOT NULL OR NEW.activation_confirmed_at IS NOT NULL
                   OR NEW.seal_requested_at IS NOT NULL OR NEW.reconciled_at IS NOT NULL THEN
                    RAISE EXCEPTION USING ERRCODE='23514',
                        MESSAGE='Custom source escrow identity unavailable';
                END IF;
                IF jsonb_array_length(NEW.project_ids) NOT BETWEEN 1 AND source_period.project_limit
                   OR jsonb_array_length(NEW.project_ids)<>(
                       SELECT count(DISTINCT scope.project_id)
                       FROM jsonb_array_elements_text(NEW.project_ids) scope(project_id))
                   OR EXISTS(SELECT FROM jsonb_array_elements_text(NEW.project_ids)
                      scope(project_id) WHERE NOT EXISTS(SELECT FROM public.webhooks_project p
                         WHERE p.id::text=scope.project_id AND p.account_id=NEW.workspace_id
                           AND p.environment='production' AND p.is_active)) THEN
                    RAISE EXCEPTION USING ERRCODE='23514',
                        MESSAGE='Custom source escrow project scope unavailable';
                END IF;
            ELSE
                IF (NEW.period_id,NEW.workspace_id,NEW.target_id,NEW.terms_digest,
                    NEW.runtime_manifest_digest,NEW.project_ids,NEW.units,NEW.reserved_at)
                   IS DISTINCT FROM
                   (OLD.period_id,OLD.workspace_id,OLD.target_id,OLD.terms_digest,
                    OLD.runtime_manifest_digest,OLD.project_ids,OLD.units,OLD.reserved_at)
                   OR (OLD.activation_confirmed_at IS NOT NULL AND
                      (NEW.prepared_at,NEW.preparation_expires_at,NEW.preparation_digest,
                       NEW.activation_confirmed_at,NEW.activation_digest)
                      IS DISTINCT FROM
                      (OLD.prepared_at,OLD.preparation_expires_at,OLD.preparation_digest,
                       OLD.activation_confirmed_at,OLD.activation_digest))
                   OR (OLD.seal_requested_at IS NOT NULL AND
                       NEW.seal_requested_at IS DISTINCT FROM OLD.seal_requested_at)
                   OR (OLD.reconciled_at IS NOT NULL AND
                      (NEW.reconciled_at,NEW.sealed_at,NEW.consumed,NEW.project_usage)
                      IS DISTINCT FROM
                      (OLD.reconciled_at,OLD.sealed_at,OLD.consumed,OLD.project_usage)) THEN
                    RAISE EXCEPTION USING ERRCODE='23514',
                        MESSAGE='Custom source escrow terms are immutable';
                END IF;
                -- A first settlement stamp requires the exact target financial witness.
                IF OLD.reconciled_at IS NULL AND NEW.reconciled_at IS NOT NULL THEN
                    IF to_regprocedure(
                        'hookstride_data.custom_assert_financial_reconciliation(' ||
                        'uuid,uuid,uuid,text,text,text,timestamptz,timestamptz,bigint,jsonb,timestamptz)'
                    ) IS NULL THEN
                        RAISE EXCEPTION USING ERRCODE='23514',
                            MESSAGE='Custom financial reconciliation authority is unavailable';
                    END IF;
                    PERFORM hookstride_data.custom_assert_financial_reconciliation(
                        NEW.period_id,NEW.workspace_id,NEW.target_id,NEW.terms_digest,
                        NEW.runtime_manifest_digest,NEW.activation_digest,NEW.seal_requested_at,
                        NEW.sealed_at,NEW.consumed,NEW.project_usage,NEW.reconciled_at);
                END IF;
                IF NEW.activation_confirmed_at IS DISTINCT FROM OLD.activation_confirmed_at
                   AND (NEW.seal_requested_at IS NOT NULL OR NEW.reconciled_at IS NOT NULL
                        OR NEW.preparation_expires_at<=clock_timestamp()
                        OR NOT EXISTS(SELECT FROM public.billing_customworkspaceperiod p
                           WHERE p.id=NEW.period_id AND p.workspace_id=NEW.workspace_id
                             AND p.starts_at=NEW.activation_confirmed_at
                             AND p.activation_digest=NEW.activation_digest
                             AND p.revoked_at IS NULL AND p.activation_review_at IS NULL)) THEN
                    RAISE EXCEPTION USING ERRCODE='23514',
                        MESSAGE='Custom source activation proof unavailable';
                END IF;
            END IF;
            RETURN NEW;
        END;
        $custom$;
        REVOKE ALL ON FUNCTION public.hookstride_custom_escrow_immutable() FROM PUBLIC;
""")


def remove(apps, editor):
    if editor.connection.vendor != "postgresql":
        return
    editor.execute("LOCK TABLE billing_customgoperiodallocation IN ACCESS EXCLUSIVE MODE")
    if apps.get_model("billing", "CustomGoPeriodAllocation").objects.filter(
        reconciled_at__isnull=False,
    ).exists():
        raise RuntimeError("Settled Custom financial history prevents rollback.")
    editor.execute("""
        CREATE OR REPLACE FUNCTION public.hookstride_custom_escrow_immutable() RETURNS trigger
        LANGUAGE plpgsql SET search_path=pg_catalog AS $custom$
        DECLARE source_period record;
        BEGIN
            IF TG_OP='DELETE' THEN
                IF OLD.reconciled_at IS NULL THEN
                    RAISE EXCEPTION USING ERRCODE='23514',
                        MESSAGE='Unreconciled Custom source escrow cannot be erased';
                END IF;
                RETURN OLD;
            ELSIF TG_OP='INSERT' THEN
                SELECT * INTO source_period FROM public.billing_customworkspaceperiod
                WHERE id=NEW.period_id AND workspace_id=NEW.workspace_id;
                IF NOT FOUND OR source_period.starts_at IS NOT NULL
                   OR source_period.revoked_at IS NOT NULL
                   OR source_period.activation_review_at IS NOT NULL
                   OR source_period.credit_units<>NEW.units
                   OR source_period.activation_deadline<=clock_timestamp()
                   OR NEW.target_id='00000000-0000-0000-0000-000000000000'::uuid
                   OR NOT EXISTS(SELECT FROM public.billing_customcheckoutquote q
                      JOIN public.billing_customcheckoutpolicy p ON p.id=q.policy_id
                      WHERE q.id=source_period.quote_id AND q.workspace_id=NEW.workspace_id
                        AND q.terms_digest=NEW.terms_digest
                        AND p.runtime_manifest_digest=NEW.runtime_manifest_digest)
                   OR jsonb_typeof(NEW.project_ids)<>'array'
                   OR NEW.prepared_at IS NOT NULL OR NEW.activation_confirmed_at IS NOT NULL
                   OR NEW.seal_requested_at IS NOT NULL OR NEW.reconciled_at IS NOT NULL THEN
                    RAISE EXCEPTION USING ERRCODE='23514',
                        MESSAGE='Custom source escrow identity unavailable';
                END IF;
                IF jsonb_array_length(NEW.project_ids) NOT BETWEEN 1 AND source_period.project_limit
                   OR jsonb_array_length(NEW.project_ids)<>(
                       SELECT count(DISTINCT scope.project_id)
                       FROM jsonb_array_elements_text(NEW.project_ids) scope(project_id))
                   OR EXISTS(SELECT FROM jsonb_array_elements_text(NEW.project_ids)
                      scope(project_id) WHERE NOT EXISTS(SELECT FROM public.webhooks_project p
                         WHERE p.id::text=scope.project_id AND p.account_id=NEW.workspace_id
                           AND p.environment='production' AND p.is_active)) THEN
                    RAISE EXCEPTION USING ERRCODE='23514',
                        MESSAGE='Custom source escrow project scope unavailable';
                END IF;
            ELSE
                IF (NEW.period_id,NEW.workspace_id,NEW.target_id,NEW.terms_digest,
                    NEW.runtime_manifest_digest,NEW.project_ids,NEW.units,NEW.reserved_at)
                   IS DISTINCT FROM
                   (OLD.period_id,OLD.workspace_id,OLD.target_id,OLD.terms_digest,
                    OLD.runtime_manifest_digest,OLD.project_ids,OLD.units,OLD.reserved_at)
                   OR (OLD.activation_confirmed_at IS NOT NULL AND
                      (NEW.prepared_at,NEW.preparation_expires_at,NEW.preparation_digest,
                       NEW.activation_confirmed_at,NEW.activation_digest)
                      IS DISTINCT FROM
                      (OLD.prepared_at,OLD.preparation_expires_at,OLD.preparation_digest,
                       OLD.activation_confirmed_at,OLD.activation_digest))
                   OR (OLD.seal_requested_at IS NOT NULL AND
                       NEW.seal_requested_at IS DISTINCT FROM OLD.seal_requested_at)
                   OR (OLD.reconciled_at IS NOT NULL AND
                      (NEW.reconciled_at,NEW.sealed_at,NEW.consumed,NEW.project_usage)
                      IS DISTINCT FROM
                      (OLD.reconciled_at,OLD.sealed_at,OLD.consumed,OLD.project_usage)) THEN
                    RAISE EXCEPTION USING ERRCODE='23514',
                        MESSAGE='Custom source escrow terms are immutable';
                END IF;
                -- No actual settlement/financial witness is implemented in
                -- this dormant foundation. Even a coherent-looking first
                -- source stamp cannot act as a sealed target receipt.
                IF OLD.reconciled_at IS NULL AND NEW.reconciled_at IS NOT NULL THEN
                    RAISE EXCEPTION USING ERRCODE='23514',
                        MESSAGE='Custom financial reconciliation authority is unavailable';
                END IF;
                IF NEW.activation_confirmed_at IS DISTINCT FROM OLD.activation_confirmed_at
                   AND (NEW.seal_requested_at IS NOT NULL OR NEW.reconciled_at IS NOT NULL
                        OR NEW.preparation_expires_at<=clock_timestamp()
                        OR NOT EXISTS(SELECT FROM public.billing_customworkspaceperiod p
                           WHERE p.id=NEW.period_id AND p.workspace_id=NEW.workspace_id
                             AND p.starts_at=NEW.activation_confirmed_at
                             AND p.activation_digest=NEW.activation_digest
                             AND p.revoked_at IS NULL AND p.activation_review_at IS NULL)) THEN
                    RAISE EXCEPTION USING ERRCODE='23514',
                        MESSAGE='Custom source activation proof unavailable';
                END IF;
            END IF;
            RETURN NEW;
        END;
        $custom$;
        REVOKE ALL ON FUNCTION public.hookstride_custom_escrow_immutable() FROM PUBLIC;
""")


class Migration(migrations.Migration):
    dependencies = [("billing", "0015_event_plan_activation_reconciliation")]
    operations = [migrations.RunPython(install, remove)]
