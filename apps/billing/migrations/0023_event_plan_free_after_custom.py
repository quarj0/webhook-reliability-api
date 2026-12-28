"""Allow a new calendar only after independently settled prior paid Custom.

Immutable previous guard and billing identities are retained; this successor
changes only the Custom history refusal and leaves all original Free guards.
"""
from django.db import migrations

PRIOR_GUARD = r"""
CREATE OR REPLACE FUNCTION public.hookstride_event_plan_free_guard()
    RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog AS $free$
    DECLARE scope_id uuid; lot record; evidence jsonb; now_at timestamptz;
    BEGIN
      IF TG_OP='DELETE' THEN
        RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='Free calendar history is protected';
      END IF;
      IF to_regclass('hookstride_data.event_plan_meter_lots') IS NULL THEN
        RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='Free same-database authority unavailable';
      END IF;
      PERFORM pg_advisory_xact_lock(hashtextextended(
          'hookstride-go-escrow:'||NEW.workspace_id::text,0));
      PERFORM 1 FROM public.webhooks_account WHERE id=NEW.workspace_id AND is_active FOR UPDATE
          NOWAIT;
      IF NOT FOUND THEN RAISE EXCEPTION USING ERRCODE='HSB02',
          MESSAGE='Free workspace unavailable'; END IF;
      IF TG_OP='UPDATE' THEN
        IF OLD.sealed_at IS NOT NULL OR NEW.sealed_at IS NULL
           OR (to_jsonb(NEW)-ARRAY['sealed_at','consumed','seal_reason','transition_purchase_id'])
                IS DISTINCT FROM
              (to_jsonb(OLD)-ARRAY['sealed_at','consumed','seal_reason','transition_purchase_id'])
        THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='Free calendar terms immutable'; END IF;
        SELECT * INTO lot FROM hookstride_data.event_plan_meter_lots l WHERE l.free_period_id=NEW.id
          AND l.workspace_id=NEW.workspace_id AND l.target_id=NEW.target_id FOR SHARE NOWAIT;
        IF NOT FOUND OR lot.kind<>'free' OR lot.sealed_at IS DISTINCT FROM NEW.sealed_at
           OR lot.consumed IS DISTINCT FROM NEW.consumed
           OR lot.sealed_at>clock_timestamp()
           OR NOT hookstride_data.event_plan_meter_verify_lot(NEW.workspace_id,lot.lot_id)
           OR (NEW.seal_reason='expired' AND NEW.period_ends_at>clock_timestamp())
           OR (NEW.seal_reason='paid_transition' AND NOT EXISTS(
                SELECT FROM public.billing_eventplanpurchase p
                JOIN public.controlplane_billingrecord r ON r.id=p.record_id
                WHERE p.id=NEW.transition_purchase_id AND p.workspace_id=NEW.workspace_id
                  AND p.activated_at IS NULL AND p.revoked_at IS NULL AND p.seal_requested_at
          IS NULL
                  AND r.status='succeeded' AND r.provider='direct' AND r.provider_status='success'
                  AND p.activation_deadline>clock_timestamp()))
        THEN RAISE EXCEPTION USING ERRCODE='HSB02',
          MESSAGE='Free terminal source proof unavailable'; END IF;
        RETURN NEW;
      END IF;
      now_at:=clock_timestamp();
      IF NEW.calendar_month IS DISTINCT FROM date_trunc('month',now_at AT TIME ZONE 'UTC')::date
         OR NEW.period_starts_at IS DISTINCT FROM (NEW.calendar_month::timestamp AT TIME ZONE 'UTC')
         OR NEW.period_ends_at IS DISTINCT FROM
             ((NEW.calendar_month::timestamp+interval '1 month') AT TIME ZONE 'UTC')
         OR NEW.activated_at>now_at OR NEW.activated_at<now_at-interval '15 seconds'
         OR NEW.sealed_at IS NOT NULL
         OR NEW.target_id IS DISTINCT FROM (SELECT id FROM
          hookstride_data.workspace_escrow_authority WHERE singleton)
         OR NEW.terms_sha256 IS DISTINCT FROM
              encode(sha256(convert_to('hookstride-free-calendar-50k-payload64-v1','UTF8')),'hex')
      THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='Free calendar or target differs'; END IF;
      SELECT s.id INTO scope_id FROM public.webhooks_project s
      JOIN hookstride_data.projects p ON p.id=s.id
      JOIN hookstride_data.workspace_intake_projects b ON b.project_id=p.id AND
          b.workspace_id=s.account_id
      WHERE s.id=NEW.activation_project_id AND s.account_id=NEW.workspace_id
        AND p.active AND s.is_active AND s.environment='production' AND p.environment='production'
        AND s.django_admission_epoch IS NOT NULL AND p.config_expires_at>clock_timestamp()
      FOR SHARE OF s,p,b NOWAIT;
      IF NOT FOUND OR (SELECT count(*) FROM public.webhooks_project s
          WHERE s.account_id=NEW.workspace_id AND s.environment='production' AND s.is_active)<>1
      THEN RAISE EXCEPTION USING ERRCODE='HSB02',
          MESSAGE='Free exact single project unavailable'; END IF;
      -- Preserve every old current-calendar source/target record. Previously
      -- admitted old funded deliveries may remain queued; no drain or reset.
      IF EXISTS(SELECT FROM public.billing_workspacegoallocation legacy_source
           WHERE legacy_source.workspace_id=NEW.workspace_id
             AND (legacy_source.month=NEW.calendar_month OR legacy_source.consumed IS NULL))
         OR EXISTS(SELECT FROM hookstride_data.workspace_intake_grants legacy_target
           WHERE legacy_target.workspace_id=NEW.workspace_id
             AND (legacy_target.month=NEW.calendar_month OR legacy_target.sealed_at IS NULL))
         OR EXISTS(SELECT FROM public.webhooks_usagemonthly u
           JOIN public.webhooks_project p ON p.id=u.project_id
           WHERE p.account_id=NEW.workspace_id AND p.environment='production'
             AND u.period_start=NEW.calendar_month AND (u.events_ingested>0 OR
          u.go_events_ingested>0))
         OR EXISTS(SELECT FROM hookstride_data.monthly_usage u
           JOIN hookstride_data.workspace_intake_projects p ON p.project_id=u.project_id
           WHERE p.workspace_id=NEW.workspace_id AND u.month=NEW.calendar_month AND u.accepted>0)
         OR EXISTS(SELECT FROM hookstride_data.credit_holds WHERE workspace_id=NEW.workspace_id
          AND state='held')
      THEN RAISE EXCEPTION USING ERRCODE='HSB02',
          MESSAGE='Current calendar or legacy holds retain previous terms'; END IF;
      IF (
        EXISTS(SELECT FROM public.billing_workspacegoallocation s
          WHERE s.workspace_id=NEW.workspace_id AND (
            s.consumed IS NULL OR s.observed_consumed IS NOT NULL OR s.usage_observed_at IS NULL
            OR (s.target_id IS NOT NULL AND s.target_id IS DISTINCT FROM NEW.target_id)
            OR jsonb_typeof(s.project_ids) IS DISTINCT FROM 'array'
            OR jsonb_array_length(s.project_ids)=0
            OR jsonb_array_length(s.project_ids)<>(SELECT count(DISTINCT item.id)
                FROM jsonb_array_elements_text(s.project_ids) item(id))
            OR EXISTS(SELECT FROM jsonb_array_elements_text(s.project_ids) item(id)
              WHERE NOT EXISTS(SELECT FROM public.webhooks_project wp
               WHERE wp.id::text=item.id AND wp.account_id=NEW.workspace_id
                 AND wp.environment='production'))
            OR (s.target_id IS NULL AND (s.consumed<>0
                OR s.project_usage IS DISTINCT FROM '{}'::jsonb
                OR EXISTS(SELECT FROM hookstride_data.workspace_intake_grants g
                    WHERE g.workspace_id=s.workspace_id AND g.month=s.month)
                OR EXISTS(SELECT FROM hookstride_data.monthly_usage u
                    JOIN hookstride_data.workspace_intake_projects b ON b.project_id=u.project_id
                    WHERE b.workspace_id=s.workspace_id AND u.month=s.month AND u.accepted>0)
                OR EXISTS(SELECT FROM public.webhooks_usagemonthly u
                    JOIN public.webhooks_project wp ON wp.id=u.project_id
                    WHERE wp.account_id=s.workspace_id AND wp.environment='production'
                      AND u.period_start=s.month AND u.go_events_ingested>0)))
          ))
                OR EXISTS(SELECT FROM public.billing_workspacegoallocation s
                    WHERE s.workspace_id=NEW.workspace_id
                      AND s.target_id=NEW.target_id AND NOT EXISTS(
                        SELECT FROM hookstride_data.workspace_intake_grants prior
                        WHERE prior.allocation_id=s.id AND prior.workspace_id=s.workspace_id))
                OR EXISTS(SELECT FROM hookstride_data.workspace_intake_grants prior
                    LEFT JOIN public.billing_workspacegoallocation s ON s.id=prior.allocation_id
                    WHERE prior.workspace_id=NEW.workspace_id AND (
                        prior.sealed_at IS NULL OR s.id IS NULL
                        OR s.workspace_id<>prior.workspace_id
                        OR s.target_id IS DISTINCT FROM NEW.target_id
                        OR s.epoch IS DISTINCT FROM prior.allocation_epoch
                        OR s.month<>prior.month OR s.units<>prior.allocated
                        OR s.expires_at<>prior.expires_at
                        OR s.consumed IS DISTINCT FROM prior.consumed
                        OR s.observed_consumed IS NOT NULL OR s.usage_observed_at IS NULL
                        OR s.usage_observed_at<prior.sealed_at
                        OR jsonb_typeof(s.project_ids) IS DISTINCT FROM 'array'
                        OR jsonb_array_length(s.project_ids)=0
                        OR EXISTS(SELECT FROM jsonb_array_elements_text(s.project_ids) item(id)
                            WHERE NOT EXISTS(SELECT FROM public.webhooks_project wp
                                WHERE wp.id::text=item.id AND wp.account_id=NEW.workspace_id
                                  AND wp.environment='production'))
                        OR (SELECT jsonb_agg(gp.project_id::text ORDER BY gp.project_id::text)
                            FROM hookstride_data.workspace_intake_grant_projects gp
                            WHERE gp.allocation_id=prior.allocation_id) IS DISTINCT FROM
                           (SELECT jsonb_agg(item.id ORDER BY item.id)
                            FROM jsonb_array_elements_text(s.project_ids) item(id))
                        OR s.project_usage IS DISTINCT FROM (SELECT coalesce(
                            jsonb_object_agg(gp.project_id::text,u.accepted),'{}'::jsonb)
                            FROM hookstride_data.workspace_intake_grant_projects gp
                            JOIN hookstride_data.monthly_usage u ON u.project_id=gp.project_id
                            WHERE gp.allocation_id=prior.allocation_id AND u.month=prior.month
                              AND u.accepted>0)
                        OR prior.consumed<>(SELECT coalesce(sum(u.accepted),0)
                            FROM hookstride_data.workspace_intake_grant_projects gp
                            JOIN hookstride_data.monthly_usage u ON u.project_id=gp.project_id
                            WHERE gp.allocation_id=prior.allocation_id AND u.month=prior.month
                              AND u.accepted>0)
                        OR EXISTS(SELECT FROM hookstride_data.workspace_intake_projects b
                            JOIN hookstride_data.monthly_usage u ON u.project_id=b.project_id
                            WHERE b.workspace_id=prior.workspace_id AND u.month=prior.month
                              AND u.accepted>0 AND NOT EXISTS(
                                SELECT FROM hookstride_data.workspace_intake_grant_projects gp
                                WHERE gp.allocation_id=prior.allocation_id
                                  AND gp.project_id=b.project_id))
                        OR EXISTS(SELECT FROM hookstride_data.workspace_intake_grant_projects gp
                            JOIN hookstride_data.monthly_usage u ON u.project_id=gp.project_id
                            WHERE gp.allocation_id=prior.allocation_id AND u.month=prior.month
                              AND u.accepted>0 AND NOT EXISTS(
                                SELECT FROM public.webhooks_usagemonthly source_usage
                                WHERE source_usage.project_id=gp.project_id
                                  AND source_usage.period_start=prior.month
                                  AND source_usage.go_events_ingested=u.accepted))
                        OR EXISTS(SELECT FROM public.webhooks_usagemonthly su
                            JOIN public.webhooks_project wp ON wp.id=su.project_id
                            WHERE wp.account_id=prior.workspace_id AND wp.environment='production'
                              AND su.period_start=prior.month AND su.go_events_ingested>0
                              AND NOT EXISTS(SELECT FROM
          hookstride_data.workspace_intake_grant_projects gp
                                JOIN hookstride_data.monthly_usage u ON u.project_id=gp.project_id
                                WHERE gp.allocation_id=prior.allocation_id AND u.month=prior.month
                                  AND gp.project_id=su.project_id AND
          u.accepted=su.go_events_ingested))
                    ))
                OR EXISTS(SELECT FROM public.webhooks_usagemonthly su
                    JOIN public.webhooks_project wp ON wp.id=su.project_id
                    WHERE wp.account_id=NEW.workspace_id AND wp.environment='production'
                      AND su.go_events_ingested>0 AND NOT EXISTS(
                        SELECT FROM hookstride_data.workspace_intake_grants g
                        JOIN hookstride_data.workspace_intake_grant_projects gp ON
          gp.allocation_id=g.allocation_id
                        JOIN hookstride_data.monthly_usage u ON u.project_id=gp.project_id AND
          u.month=g.month
                        WHERE g.workspace_id=NEW.workspace_id AND g.month=su.period_start
                          AND g.sealed_at IS NOT NULL AND gp.project_id=su.project_id
                          AND u.accepted=su.go_events_ingested))
                OR EXISTS(SELECT FROM hookstride_data.monthly_usage u
                    JOIN hookstride_data.workspace_intake_projects b ON b.project_id=u.project_id
                    WHERE b.workspace_id=NEW.workspace_id AND u.accepted>0 AND NOT EXISTS(
                      SELECT FROM hookstride_data.workspace_intake_grants g
                      JOIN hookstride_data.workspace_intake_grant_projects gp ON
          gp.allocation_id=g.allocation_id
                      WHERE g.workspace_id=NEW.workspace_id AND g.month=u.month
                        AND g.sealed_at IS NOT NULL AND gp.project_id=u.project_id))
            ) THEN
                RAISE EXCEPTION USING ERRCODE='23514',
                    MESSAGE='Historical calendar reconciliation differs';
            END IF;

      IF EXISTS(SELECT FROM public.controlplane_projectsubscription s
          JOIN public.webhooks_project p ON p.id=s.project_id
          WHERE p.account_id=NEW.workspace_id AND p.environment='production' AND (
             (s.plan_code='team' AND (s.current_period_end>now_at OR
                 (s.status='active' AND s.current_period_end IS NULL)))
             OR (s.plan_code='flex' AND (coalesce(s.metadata->>'flex_credits','0') !~ '^0$'
                 OR (s.metadata ? 'flex_credits' AND
                     jsonb_typeof(s.metadata->'flex_credits') IS DISTINCT FROM 'number')))
             OR (s.provider NOT IN('direct','manual') AND s.status<>'inactive')))
      THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='Prior paid plan retains its terms';
          END IF;
      IF EXISTS(SELECT FROM hookstride_data.event_plan_meter_lots
                 WHERE workspace_id=NEW.workspace_id AND sealed_at IS NULL)
         OR EXISTS(SELECT FROM public.billing_customworkspaceperiod
                    WHERE workspace_id=NEW.workspace_id AND starts_at IS NOT NULL)
      THEN RAISE EXCEPTION USING ERRCODE='HSB02',
          MESSAGE='Prior versioned authority requires reconciliation'; END IF;
      IF EXISTS(SELECT FROM public.billing_eventplanpurchase
                 WHERE workspace_id=NEW.workspace_id AND activated_at IS NOT NULL)
         OR EXISTS(SELECT FROM public.billing_eventplanlegacyreservation WHERE
          workspace_id=NEW.workspace_id)
      THEN
        IF to_regclass('public.billing_eventplanlotreconciliation') IS NULL THEN
           RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='Paid lot financial proof unavailable';
        END IF;
        IF EXISTS(SELECT FROM public.billing_eventplanpurchase p
             LEFT JOIN hookstride_data.event_plan_meter_lots l ON l.purchase_id=p.id
                AND l.workspace_id=p.workspace_id AND l.target_id=NEW.target_id
             LEFT JOIN public.billing_eventplanlotreconciliation f ON f.lot_id=l.lot_id
                AND f.purchase_id=p.id AND f.workspace_id=p.workspace_id AND f.target_id=l.target_id
             WHERE p.workspace_id=NEW.workspace_id AND p.activated_at IS NOT NULL
               AND (l.lot_id IS NULL OR l.sealed_at IS NULL OR f.lot_id IS NULL
                    OR f.consumed IS DISTINCT FROM l.consumed OR f.sealed_at IS DISTINCT FROM
          l.sealed_at))
           OR EXISTS(SELECT FROM public.billing_eventplanlegacyreservation p
             LEFT JOIN hookstride_data.event_plan_meter_lots l ON l.source_reservation_id=p.id
                AND l.workspace_id=p.workspace_id AND l.target_id=NEW.target_id
             LEFT JOIN public.billing_eventplanlotreconciliation f ON f.lot_id=l.lot_id
                AND f.legacy_reservation_id=p.id AND f.workspace_id=p.workspace_id AND
          f.target_id=l.target_id
             WHERE p.workspace_id=NEW.workspace_id AND
               (l.lot_id IS NULL OR l.sealed_at IS NULL OR f.lot_id IS NULL
                OR f.consumed IS DISTINCT FROM l.consumed OR f.sealed_at IS DISTINCT FROM
          l.sealed_at))
        THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='Paid lot financial proof differs';
          END IF;
      END IF;
      evidence:=jsonb_build_object('workspace',NEW.workspace_id,'target',NEW.target_id,
        'month',NEW.calendar_month,'project',NEW.activation_project_id,
        'manifest',NEW.runtime_manifest_digest,'activated_at',NEW.activated_at,'terms',
          NEW.terms_sha256);
      IF NEW.source_digest IS DISTINCT FROM encode(sha256(convert_to(evidence::text,'UTF8')),'hex')
      THEN RAISE EXCEPTION USING ERRCODE='HSB02',MESSAGE='Free exact source digest differs'; END IF;
      RETURN NEW;
    END;
    $free$;
"""

FORMER_CUSTOM_GUARD = """OR EXISTS(SELECT FROM public.billing_customworkspaceperiod
                    WHERE workspace_id=NEW.workspace_id AND starts_at IS NOT NULL)"""
RECONCILED_CUSTOM_GUARD = """OR NOT public.hookstride_free_custom_history_closed(
                    NEW.workspace_id,NEW.target_id,now_at)"""
if PRIOR_GUARD.count(FORMER_CUSTOM_GUARD) != 1:
    raise RuntimeError("Original immutable Free Custom guard differs.")
CURRENT_GUARD = PRIOR_GUARD.replace(
    FORMER_CUSTOM_GUARD, RECONCILED_CUSTOM_GUARD, 1
)

HISTORY = r"""
CREATE FUNCTION public.hookstride_free_custom_history_closed(
    wid uuid, target uuid, observed timestamptz
) RETURNS boolean LANGUAGE plpgsql SET search_path=pg_catalog AS $history$
DECLARE prior record;
BEGIN
    IF observed IS NULL OR NOT pg_try_advisory_xact_lock(
        hashtextextended('hookstride-go-escrow:'||wid::text,0))
       OR EXISTS(SELECT FROM public.billing_workspaceenterprisecontract c
          WHERE c.workspace_id=wid AND c.status='approved' AND c.valid_until>observed)
    THEN RETURN false; END IF;
    IF to_regclass('hookstride_data.custom_period_grants') IS NULL THEN
        RETURN NOT EXISTS(SELECT FROM public.billing_customworkspaceperiod p
          WHERE p.workspace_id=wid AND p.starts_at IS NOT NULL);
    END IF;
    IF EXISTS(SELECT FROM hookstride_data.custom_period_grants g
          LEFT JOIN public.billing_customworkspaceperiod p
            ON p.id=g.period_id AND p.workspace_id=g.workspace_id
          LEFT JOIN public.billing_customgoperiodallocation a
            ON a.period_id=p.id AND a.workspace_id=p.workspace_id AND a.target_id=g.target_id
          WHERE g.workspace_id=wid AND (
            p.id IS NULL OR p.starts_at IS NULL OR p.ends_at IS NULL OR p.ends_at>observed
            OR a.period_id IS NULL OR a.target_id IS DISTINCT FROM target
            OR g.target_id IS DISTINCT FROM target OR g.sealed_at IS NULL
            OR g.authority_until IS NOT NULL OR a.reconciled_at IS NULL
            OR a.sealed_at IS DISTINCT FROM g.sealed_at OR a.consumed IS DISTINCT FROM g.consumed))
    THEN RETURN false; END IF;
    FOR prior IN
        SELECT p.id, p.ends_at, a.target_id, a.terms_digest, a.runtime_manifest_digest,
          a.activation_digest, a.seal_requested_at, a.sealed_at, a.consumed,
          a.project_usage, a.reconciled_at, a.period_id
        FROM public.billing_customworkspaceperiod p
        LEFT JOIN public.billing_customgoperiodallocation a
          ON a.period_id=p.id AND a.workspace_id=p.workspace_id
        WHERE p.workspace_id=wid AND p.starts_at IS NOT NULL
        ORDER BY p.id
    LOOP
        IF prior.period_id IS NULL OR prior.ends_at IS NULL OR prior.ends_at>observed
           OR prior.target_id IS DISTINCT FROM target OR prior.reconciled_at IS NULL
           OR to_regprocedure('hookstride_data.custom_assert_financial_reconciliation('
                'uuid,uuid,uuid,text,text,text,timestamptz,timestamptz,bigint,jsonb,timestamptz)')
              IS NULL
        THEN RETURN false; END IF;
        PERFORM hookstride_data.custom_assert_financial_reconciliation(
            prior.id,wid,prior.target_id,prior.terms_digest,prior.runtime_manifest_digest,
            prior.activation_digest,prior.seal_requested_at,prior.sealed_at,
            prior.consumed,prior.project_usage,prior.reconciled_at);
    END LOOP;
    RETURN true;
END;
$history$;
REVOKE ALL ON FUNCTION public.hookstride_free_custom_history_closed(uuid,uuid,timestamptz)
  FROM PUBLIC;
DO $acl$
BEGIN
    IF EXISTS(SELECT FROM pg_roles r WHERE r.oid<>current_user::regrole::oid
          AND NOT r.rolsuper AND (
            has_function_privilege(r.oid,
              'public.hookstride_free_custom_history_closed(uuid,uuid,timestamptz)','EXECUTE')
            OR pg_has_role(r.oid,current_user::regrole::oid,'MEMBER')))
    THEN RAISE insufficient_privilege USING MESSAGE='Free history owner scope unavailable';
    END IF;
END;
$acl$;

"""


def install(apps, editor):
    if editor.connection.vendor != "postgresql":
        return
    editor.execute(HISTORY, params=None)
    editor.execute(CURRENT_GUARD, params=None)


def remove(apps, editor):
    if editor.connection.vendor != "postgresql":
        return
    editor.execute(
        "LOCK TABLE public.billing_eventplanfreeperiod,"
        " public.billing_customworkspaceperiod IN ACCESS EXCLUSIVE MODE"
    )
    with editor.connection.cursor() as cursor:
        cursor.execute("""
            SELECT EXISTS(SELECT FROM public.billing_eventplanfreeperiod f
               JOIN public.billing_customworkspaceperiod p ON p.workspace_id=f.workspace_id
               WHERE p.starts_at IS NOT NULL AND p.starts_at<=f.activated_at)
        """)
        if cursor.fetchone() != (False,):
            raise RuntimeError("Cannot reverse subsequent verified Free calendar authority.")
    editor.execute(PRIOR_GUARD, params=None)
    editor.execute(
        "DROP FUNCTION public.hookstride_free_custom_history_closed(uuid,uuid,timestamptz)"
    )


class Migration(migrations.Migration):
    dependencies = [("billing", "0022_merge_versioned_notice_and_custom_cancellation")]
    operations = [migrations.RunPython(install, remove)]
