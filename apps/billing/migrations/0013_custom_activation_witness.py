"""Require a real same-database witness for the dormant paid clock."""

from django.db import migrations


def install(apps, editor):
    if editor.connection.vendor != "postgresql":
        return
    editor.execute("""
        CREATE FUNCTION public.hookstride_assert_custom_activation_witness(
            pid uuid, require_active boolean, first_activation boolean
        ) RETURNS void LANGUAGE plpgsql SET search_path=pg_catalog AS $custom$
        DECLARE source_period record; allocation record;
        BEGIN
            SELECT * INTO source_period FROM public.billing_customworkspaceperiod WHERE id=pid;
            IF NOT FOUND THEN
                RAISE EXCEPTION USING ERRCODE='23514',MESSAGE='Custom period witness missing';
            END IF;
            SELECT * INTO allocation FROM public.billing_customgoperiodallocation
                WHERE period_id=pid AND workspace_id=source_period.workspace_id;
            IF source_period.starts_at IS NULL THEN
                IF require_active OR (FOUND AND allocation.activation_confirmed_at IS NOT NULL) THEN
                    RAISE EXCEPTION USING ERRCODE='23514',
                        MESSAGE='Custom source witness unavailable';
                END IF;
                RETURN;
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
            -- Existing grant rows are the actual target-side source of truth.
            -- Refuse old orphan/sealed-only authority and any unconsumed
            -- source record, even when a caller bypasses the Python helper.
            -- Prior already-settled records on a different target are not
            -- reinterpreted as this target's capacity.
            IF first_activation AND (
                EXISTS(SELECT FROM public.billing_workspacegoallocation s
                    WHERE s.workspace_id=source_period.workspace_id AND s.consumed IS NULL)
                OR EXISTS(SELECT FROM public.billing_workspacegoallocation s
                    WHERE s.workspace_id=source_period.workspace_id
                      AND s.target_id=allocation.target_id AND NOT EXISTS(
                        SELECT FROM hookstride_data.workspace_intake_grants old
                        WHERE old.allocation_id=s.id AND old.workspace_id=s.workspace_id))
                OR EXISTS(SELECT FROM hookstride_data.workspace_intake_grants old
                    LEFT JOIN public.billing_workspacegoallocation s ON s.id=old.allocation_id
                    WHERE old.workspace_id=source_period.workspace_id AND (
                        old.sealed_at IS NULL OR s.id IS NULL OR s.workspace_id<>old.workspace_id
                        OR s.target_id IS DISTINCT FROM allocation.target_id
                        OR s.epoch IS DISTINCT FROM old.allocation_epoch
                        OR s.month<>old.month OR s.units<>old.allocated
                        OR s.expires_at<>old.expires_at
                        OR s.consumed IS DISTINCT FROM old.consumed
                        OR s.observed_consumed IS NOT NULL OR s.usage_observed_at IS NULL
                        OR s.usage_observed_at<old.sealed_at
                        OR jsonb_typeof(s.project_ids) IS DISTINCT FROM 'array'
                        OR jsonb_array_length(s.project_ids)=0
                        OR (SELECT jsonb_agg(gp.project_id::text ORDER BY gp.project_id::text)
                            FROM hookstride_data.workspace_intake_grant_projects gp
                            WHERE gp.allocation_id=old.allocation_id) IS DISTINCT FROM
                           (SELECT jsonb_agg(item.id ORDER BY item.id)
                            FROM jsonb_array_elements_text(s.project_ids) item(id))
                        OR s.project_usage IS DISTINCT FROM (SELECT coalesce(
                            jsonb_object_agg(gp.project_id::text,u.accepted),'{}'::jsonb)
                            FROM hookstride_data.workspace_intake_grant_projects gp
                            JOIN hookstride_data.monthly_usage u ON u.project_id=gp.project_id
                            WHERE gp.allocation_id=old.allocation_id AND u.month=old.month
                              AND u.accepted>0)
                        OR old.consumed<>(SELECT coalesce(sum(u.accepted),0)
                            FROM hookstride_data.workspace_intake_grant_projects gp
                            JOIN hookstride_data.monthly_usage u ON u.project_id=gp.project_id
                            WHERE gp.allocation_id=old.allocation_id AND u.month=old.month
                              AND u.accepted>0)
                        OR EXISTS(SELECT FROM hookstride_data.workspace_intake_projects b
                            JOIN hookstride_data.monthly_usage u ON u.project_id=b.project_id
                            WHERE b.workspace_id=old.workspace_id AND u.month=old.month
                              AND u.accepted>0 AND NOT EXISTS(
                                SELECT FROM hookstride_data.workspace_intake_grant_projects gp
                                WHERE gp.allocation_id=old.allocation_id
                                  AND gp.project_id=b.project_id))
                        OR EXISTS(SELECT FROM hookstride_data.workspace_intake_grant_projects gp
                            JOIN hookstride_data.monthly_usage u ON u.project_id=gp.project_id
                            WHERE gp.allocation_id=old.allocation_id AND u.month=old.month
                              AND u.accepted>0 AND NOT EXISTS(
                                SELECT FROM public.webhooks_usagemonthly source_usage
                                WHERE source_usage.project_id=gp.project_id
                                  AND source_usage.period_start=old.month
                                  AND source_usage.go_events_ingested=u.accepted))
                    ))
            ) THEN
                RAISE EXCEPTION USING ERRCODE='23514',
                    MESSAGE='Custom legacy reconciliation differs';
            END IF;
            -- First activation must actually be usable at the commit boundary.
            -- Later historical refund/revoke/seal/expiry retains its receipt.
            IF first_activation AND NOT EXISTS(
                SELECT FROM hookstride_data.custom_period_grants g
                JOIN hookstride_data.custom_period_preparations prep ON prep.period_id=g.period_id
                JOIN public.webhooks_account w ON w.id=source_period.workspace_id AND w.is_active
                JOIN public.billing_workspaceenterprisecontract c ON c.id=g.contract_id
                JOIN public.billing_customcheckoutquote q ON q.id=source_period.quote_id
                JOIN public.controlplane_billingrecord r ON r.id=g.billing_record_id
                JOIN public.controlplane_projectsubscription sub ON sub.id=r.subscription_id
                JOIN public.webhooks_project pay_project ON pay_project.id=sub.project_id
                WHERE g.period_id=pid AND g.sealed_at IS NULL AND g.consumed=0
                  AND g.authority_until>clock_timestamp() AND g.ends_at>clock_timestamp()
                  AND source_period.revoked_at IS NULL
                  AND source_period.activation_review_at IS NULL
                  AND allocation.seal_requested_at IS NULL AND allocation.reconciled_at IS NULL
                  AND c.workspace_id=source_period.workspace_id AND c.status='approved'
                  AND c.valid_from=g.starts_at AND c.valid_until=g.ends_at
                  AND c.approved_at=g.starts_at
                  AND c.reference='self-service-custom:'||source_period.quote_id::text
                  AND r.status='succeeded' AND r.provider_status='success'
                  AND r.plan_code='custom' AND r.provider='direct'
                  AND r.currency=q.currency AND r.amount_minor=q.amount_minor
                  AND q.workspace_id=g.workspace_id AND q.project_id=pay_project.id
                  AND pay_project.account_id=g.workspace_id
                  AND pay_project.is_active AND pay_project.environment='production'
                  AND prep.workspace_id=g.workspace_id AND prep.target_id=g.target_id
                  AND prep.billing_record_id=g.billing_record_id AND prep.allocated=g.allocated
                  AND prep.project_limit=g.project_limit AND prep.retention_days=g.retention_days
                  AND prep.delivery_capacity_per_second=g.delivery_capacity_per_second
                  AND prep.payload_policy=g.payload_policy
                  AND prep.terms_sha256=g.terms_sha256
                  AND prep.runtime_manifest_digest=g.runtime_manifest_digest
                  AND prep.prepared_at=allocation.prepared_at
                  AND prep.expires_at=allocation.preparation_expires_at
                  AND prep.expires_at>clock_timestamp()
                  AND prep.expires_at<=source_period.activation_deadline
                  AND (SELECT jsonb_agg(item.id::text ORDER BY item.id)
                       FROM unnest(prep.project_ids) item(id))=allocation.project_ids
                  AND NOT EXISTS(SELECT FROM hookstride_data.custom_period_projects gp
                    WHERE gp.period_id=pid AND NOT EXISTS(
                       SELECT FROM hookstride_data.workspace_intake_projects b
                       JOIN hookstride_data.projects p ON p.id=b.project_id
                       JOIN public.webhooks_project sp ON sp.id=p.id
                       WHERE b.project_id=gp.project_id AND b.workspace_id=g.workspace_id
                         AND p.active AND p.environment='production'
                         AND sp.is_active AND sp.environment='production'
                         AND sp.account_id=g.workspace_id))
            ) THEN
                RAISE EXCEPTION USING ERRCODE='23514',MESSAGE='Custom first authority is unusable';
            END IF;
        END;
        $custom$;
        REVOKE ALL ON FUNCTION public.hookstride_assert_custom_activation_witness(
            uuid,boolean,boolean) FROM PUBLIC;
        CREATE FUNCTION public.hookstride_custom_activation_witness() RETURNS trigger
        LANGUAGE plpgsql SET search_path=pg_catalog AS $custom$
        DECLARE pid uuid; first_activation boolean;
        BEGIN
            IF TG_TABLE_NAME='billing_customworkspaceperiod' THEN
                pid:=NEW.id;
                first_activation:=CASE WHEN TG_OP='INSERT' THEN true ELSE OLD.starts_at IS NULL END;
            ELSE
                pid:=NEW.period_id;
                first_activation:=CASE WHEN TG_OP='INSERT' THEN true
                    ELSE OLD.activation_confirmed_at IS NULL END;
            END IF;
            PERFORM public.hookstride_assert_custom_activation_witness(pid,false,first_activation);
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
        DROP FUNCTION public.hookstride_assert_custom_activation_witness(uuid,boolean,boolean);
    """)


class Migration(migrations.Migration):
    dependencies = [("billing", "0012_custom_period_allocation_guards")]
    operations = [migrations.RunPython(install, remove)]
