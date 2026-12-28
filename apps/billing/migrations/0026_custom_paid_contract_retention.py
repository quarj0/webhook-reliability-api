from django.db import migrations

FORWARD = r"""
CREATE FUNCTION public.hookstride_guard_custom_contract_retention()
RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog AS $fn$
BEGIN
 IF NEW.retention_days IS DISTINCT FROM OLD.retention_days
   AND EXISTS(SELECT FROM public.billing_customworkspaceperiod p
     WHERE p.contract_id=OLD.id AND p.workspace_id=OLD.workspace_id
       AND p.starts_at IS NOT NULL)
 THEN RAISE EXCEPTION USING ERRCODE='23514',MESSAGE='paid Custom retention is immutable'; END IF;
 RETURN NEW;
END;
$fn$;
REVOKE ALL ON FUNCTION public.hookstride_guard_custom_contract_retention() FROM PUBLIC;
CREATE TRIGGER wh_custom_contract_retention_immutable
 BEFORE UPDATE OF retention_days ON public.billing_workspaceenterprisecontract
 FOR EACH ROW EXECUTE FUNCTION public.hookstride_guard_custom_contract_retention();

CREATE FUNCTION public.hookstride_require_custom_contract_retention()
RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog AS $fn$
BEGIN
 IF NEW.starts_at IS NOT NULL AND NOT EXISTS(
   SELECT FROM public.billing_workspaceenterprisecontract c WHERE c.id=NEW.contract_id
     AND c.workspace_id=NEW.workspace_id
     AND c.retention_days=NEW.retention_days
   FOR SHARE NOWAIT)
 THEN RAISE EXCEPTION USING ERRCODE='23514',MESSAGE='paid Custom retention differs'; END IF;
 RETURN NEW;
END;
$fn$;
REVOKE ALL ON FUNCTION public.hookstride_require_custom_contract_retention() FROM PUBLIC;
CREATE CONSTRAINT TRIGGER wh_custom_contract_retention_exact
 AFTER INSERT OR UPDATE ON public.billing_customworkspaceperiod
 DEFERRABLE INITIALLY DEFERRED FOR EACH ROW
 EXECUTE FUNCTION public.hookstride_require_custom_contract_retention();

-- This additive composition must not invent commercial terms for any
-- previously paid source that already existed under a different schema.
DO $verify$
BEGIN
 IF EXISTS(SELECT FROM public.billing_customworkspaceperiod p
   LEFT JOIN public.billing_workspaceenterprisecontract c
     ON c.id=p.contract_id AND c.workspace_id=p.workspace_id
   WHERE p.starts_at IS NOT NULL AND c.retention_days IS DISTINCT FROM p.retention_days)
 THEN RAISE EXCEPTION USING ERRCODE='23514',MESSAGE='historical Custom retention requires review';
 END IF;
END;
$verify$;
"""

REVERSE = r"""
DROP TRIGGER wh_custom_contract_retention_exact ON public.billing_customworkspaceperiod;
DROP FUNCTION public.hookstride_require_custom_contract_retention();
DROP TRIGGER wh_custom_contract_retention_immutable ON public.billing_workspaceenterprisecontract;
DROP FUNCTION public.hookstride_guard_custom_contract_retention();
"""


def install_guards(apps, editor):
    if editor.connection.vendor == "postgresql":
        editor.execute(FORWARD)


def remove_guards(apps, editor):
    if editor.connection.vendor == "postgresql":
        editor.execute(
            "LOCK TABLE billing_customworkspaceperiod, billing_workspaceenterprisecontract "
            "IN ACCESS EXCLUSIVE MODE"
        )
        if apps.get_model("billing", "CustomWorkspacePeriod").objects.filter(
            starts_at__isnull=False,
        ).exists():
            raise RuntimeError("Activated Custom history prevents removing its retention guard.")
        editor.execute(REVERSE)


class Migration(migrations.Migration):
    dependencies = [("billing", "0025_join_current_contract_retention")]
    operations = [migrations.RunPython(install_guards, remove_guards)]
