"""Require a real same-database witness for the dormant paid clock."""

from django.db import migrations


def install(apps, editor):
    if editor.connection.vendor != "postgresql":
        return
    editor.execute("""
        CREATE FUNCTION public.hookstride_custom_activation_witness() RETURNS trigger
        LANGUAGE plpgsql SET search_path=pg_catalog AS $custom$
        DECLARE pid uuid; source_period record; allocation record;
        BEGIN
            IF TG_TABLE_NAME='billing_customworkspaceperiod' THEN
                pid:=NEW.id;
            ELSE
                pid:=NEW.period_id;
            END IF;
            SELECT * INTO source_period FROM public.billing_customworkspaceperiod WHERE id=pid;
            IF NOT FOUND THEN
                RAISE EXCEPTION USING ERRCODE='23514',MESSAGE='Custom period witness missing';
            END IF;
            SELECT * INTO allocation FROM public.billing_customgoperiodallocation
                WHERE period_id=pid AND workspace_id=source_period.workspace_id;
            IF source_period.starts_at IS NULL THEN
                IF FOUND AND allocation.activation_confirmed_at IS NOT NULL THEN
                    RAISE EXCEPTION USING ERRCODE='23514',MESSAGE='Custom clock mismatch';
                END IF;
                RETURN NULL;
            END IF;
            IF NOT FOUND
               OR allocation.activation_confirmed_at IS DISTINCT FROM source_period.starts_at
               OR allocation.activation_digest<>source_period.activation_digest
               OR allocation.units<>source_period.credit_units
               OR to_regclass('hookstride_data.custom_period_grants') IS NULL
               OR to_regclass('hookstride_data.custom_period_projects') IS NULL
               OR to_regclass('hookstride_data.workspace_escrow_authority') IS NULL THEN
                RAISE EXCEPTION USING ERRCODE='23514',MESSAGE='Custom target witness unavailable';
            END IF;
            IF NOT EXISTS(SELECT FROM hookstride_data.custom_period_grants g
                JOIN hookstride_data.workspace_escrow_authority a
                  ON a.singleton AND a.id=g.target_id
                JOIN public.billing_customcheckoutquote q ON q.id=source_period.quote_id
                JOIN public.billing_customcheckoutpolicy policy ON policy.id=q.policy_id
                WHERE g.period_id=pid AND g.workspace_id=source_period.workspace_id
                  AND g.target_id=allocation.target_id
                  AND g.billing_record_id=source_period.record_id
                  AND g.contract_id=source_period.contract_id
                  AND g.starts_at=source_period.starts_at
                  AND g.ends_at=source_period.ends_at AND g.published_at=g.starts_at
                  AND g.activation_digest=source_period.activation_digest
                  AND g.allocated=source_period.credit_units
                  AND g.project_limit=source_period.project_limit
                  AND g.retention_days=source_period.retention_days
                  AND g.delivery_capacity_per_second=source_period.delivery_capacity_per_second
                  AND g.payload_policy=source_period.payload_policy
                  AND g.terms_sha256=allocation.terms_digest AND g.terms_sha256=q.terms_digest
                  AND g.runtime_manifest_digest=allocation.runtime_manifest_digest
                  AND g.runtime_manifest_digest=policy.runtime_manifest_digest
                  AND (SELECT jsonb_agg(gp.project_id::text ORDER BY gp.project_id)
                       FROM hookstride_data.custom_period_projects gp
                       WHERE gp.period_id=pid AND gp.workspace_id=source_period.workspace_id)
                      = allocation.project_ids) THEN
                RAISE EXCEPTION USING ERRCODE='23514',MESSAGE='Exact Custom target witness differs';
            END IF;
            RETURN NULL;
        END;
        $custom$;
        REVOKE ALL ON FUNCTION public.hookstride_custom_activation_witness() FROM PUBLIC;
        CREATE CONSTRAINT TRIGGER wh_custom_paid_clock_target_witness
            AFTER INSERT OR UPDATE ON public.billing_customworkspaceperiod
            DEFERRABLE INITIALLY DEFERRED FOR EACH ROW
            EXECUTE FUNCTION public.hookstride_custom_activation_witness();
        CREATE CONSTRAINT TRIGGER wh_custom_escrow_target_witness
            AFTER INSERT OR UPDATE ON public.billing_customgoperiodallocation
            DEFERRABLE INITIALLY DEFERRED FOR EACH ROW
            EXECUTE FUNCTION public.hookstride_custom_activation_witness();
    """)


def remove(apps, editor):
    if editor.connection.vendor != "postgresql":
        return
    editor.execute(
        "LOCK TABLE billing_customworkspaceperiod,billing_customgoperiodallocation "
        "IN ACCESS EXCLUSIVE MODE",
    )
    if apps.get_model("billing", "CustomGoPeriodAllocation").objects.exists():
        raise RuntimeError("Custom activation witness cannot be removed with escrow history.")
    editor.execute("""
        DROP TRIGGER wh_custom_paid_clock_target_witness ON public.billing_customworkspaceperiod;
        DROP TRIGGER wh_custom_escrow_target_witness ON public.billing_customgoperiodallocation;
        DROP FUNCTION public.hookstride_custom_activation_witness();
    """)


class Migration(migrations.Migration):
    dependencies = [("billing", "0012_custom_period_allocation_guards")]
    operations = [migrations.RunPython(install, remove)]
