"""Read-only exact same-database purchase/activation preflight.

A missing operational receipt is not a commercial downgrade. This performs no
provider request, source settlement, grant publication, clock start or debit.
The durable activation transaction independently repeats all financial checks.
"""

from uuid import UUID

from django.db import DatabaseError, connection, transaction

from apps.billing.go_escrow import GoEscrowConflict, _target_usage, _usage_matches_grant
from apps.billing.models import WorkspaceGoAllocation
from apps.billing.operational_readiness import operational_evidence
from apps.controlplane.models import ProjectSubscription
from apps.webhooks.models import Project

_FULL_CONFIGURATION = (
    "hookstride_data.versioned_paid_activation_configuration_ready(uuid,uuid,text)",
    "hookstride_data.begin_paid_configuration(uuid,uuid,text)",
    "hookstride_data.finish_paid_configuration(uuid,uuid,text)",
    "hookstride_data.publish_atomic_paid_inbound_sources(uuid,uuid,text)",
    "hookstride_data.publish_atomic_paid_polling(uuid,uuid,text)",
    "hookstride_data.publish_atomic_paid_mtls(uuid,uuid,text)",
    "hookstride_data.publish_atomic_paid_replay(uuid,uuid,text)",
    "hookstride_data.versioned_delivery_configuration_fresh(uuid,boolean)",
)


def _physical_target(cursor,manifest,expected):
    cursor.execute(
        """SELECT p.target_id
           FROM hookstride_data.versioned_billing_connection_pin p
           JOIN hookstride_data.workspace_escrow_authority a ON a.singleton AND a.id=p.target_id
           JOIN pg_database d ON d.datname=current_database() AND d.oid=p.database_oid
           CROSS JOIN pg_control_system() c
           WHERE p.singleton AND p.runtime_manifest_digest=%s
             AND p.commissioning_until>clock_timestamp()
             AND p.server_address=inet_server_addr() AND p.server_port=inet_server_port()
             AND p.system_identifier_sha256=encode(
                 sha256(convert_to(c.system_identifier::text,'UTF8')),'hex')
             AND NOT pg_is_in_recovery()
             AND hookstride_data.versioned_billing_connection_pins_private()
           FOR SHARE OF p,a NOWAIT""",
        (manifest,),
    )
    row=cursor.fetchone()
    if row is None or (expected is not None and row[0]!=expected):
        return None
    return row[0]


def _legacy_transfer_exact(cursor,workspace,target):
    old=list(WorkspaceGoAllocation.objects.select_for_update(nowait=True,of=("self",)).filter(
        workspace_id=workspace,consumed__isnull=True,
    ).select_related("subscription").order_by("month")[:13])
    cursor.execute(
        """SELECT allocation_id,month,allocation_epoch,allocated,expires_at,consumed
           FROM hookstride_data.workspace_intake_grants
           WHERE workspace_id=%s AND sealed_at IS NULL ORDER BY month LIMIT 13 FOR SHARE NOWAIT""",
        (workspace,),
    )
    grants=cursor.fetchall()
    if len(old)>12 or len(old)!=len(grants):
        return False
    for allocation,grant in zip(old,grants,strict=True):
        if (
            allocation.target_id!=target or allocation.refund_seal_requested_at is not None
            or grant[:5]!=(allocation.pk,allocation.month,allocation.epoch,
                           allocation.units,allocation.expires_at)
            or not isinstance(allocation.project_ids,list) or not allocation.project_ids
            or len(set(allocation.project_ids))!=len(allocation.project_ids)
            or Project.objects.filter(
                pk__in=allocation.project_ids,account_id=workspace,environment=Project.Environment.PRODUCTION,
            ).count()!=len(allocation.project_ids)
        ):
            return False
        cursor.execute(
            "SELECT project_id FROM hookstride_data.workspace_intake_grant_projects "
            "WHERE allocation_id=%s FOR SHARE NOWAIT",(allocation.pk,),
        )
        if {str(project_id) for project_id, in cursor}!=set(allocation.project_ids):
            return False
        consumed=grant[5]
        usage=_target_usage(cursor,workspace,allocation.month)
        if (
            not _usage_matches_grant(allocation,consumed,usage)
            or any(usage.get(key,0)<value for key,value in (allocation.project_usage or {}).items())
        ):
            return False
        if allocation.source==WorkspaceGoAllocation.Source.FLEX:
            subscription=ProjectSubscription.objects.select_for_update(nowait=True).filter(
                pk=allocation.subscription_id,project__account_id=workspace,
                project__environment=Project.Environment.PRODUCTION,
            ).first()
            metadata=getattr(subscription,"metadata",None)
            balance=metadata.get("flex_credits",0) if isinstance(metadata,dict) else None
            if type(balance) is not int or not 0<=consumed<=balance<2**63:
                return False
    cursor.execute(
        "SELECT EXISTS(SELECT FROM hookstride_data.credit_holds "
        "WHERE workspace_id=%s AND state='held')",
        (workspace,),
    )
    return cursor.fetchone()==(False,)


def _configuration_available(cursor,workspace,target,projects,*,current_only=False):
    for project in projects:
        cursor.execute(
            """SELECT p.active,p.environment,p.delivery_authority_handoff_epoch,
                      p.delivery_authority_epoch,p.config_expires_at>clock_timestamp(),p.config_generation,
                      p.delivery_authority_login,p.versioned_delivery_target_id,p.versioned_billing_target_id,
                      b.workspace_id
               FROM hookstride_data.projects p
               LEFT JOIN hookstride_data.workspace_intake_projects b ON b.project_id=p.id
               WHERE p.id=%s FOR SHARE OF p NOWAIT""",
            (project.pk,),
        )
        row=cursor.fetchone()
        if row is None:
            # Actual fleet discovery must first create the inert project shell.
            return False
        active,environment,handoff,epoch,fresh,generation,login,delivery,billing,mapped=row
        cursor.execute(
            "SELECT workspace_id FROM hookstride_data.workspace_intake_projects "
            "WHERE project_id=%s FOR SHARE NOWAIT",(project.pk,),
        )
        binding=cursor.fetchone()
        if (binding[0] if binding else None)!=mapped:
            return False
        if not active:
            if (
                current_only or environment!="production" or handoff is not None
                or epoch or login is not None or project.django_admission_epoch is not None
                or delivery is not None or billing is not None or mapped not in {None,workspace}
            ):
                return False
            cursor.execute(
                "SELECT hookstride_data.versioned_pristine_free_workspace(%s,%s)",
                (workspace,target),
            )
            if cursor.fetchone()!=(True,):
                return False
            continue
        if (
            environment!="production" or mapped!=workspace
            or project.django_admission_epoch is None
            or handoff!=project.django_admission_epoch or type(epoch) is not int or epoch<=0
            or type(generation) is not int or generation<=0 or login is None or not fresh
        ):
            return False
        cursor.execute(
            "SELECT EXISTS(SELECT FROM hookstride_data.compatible_delivery_logins "
            "WHERE login_oid=%s)",
            (login,),
        )
        if cursor.fetchone()!=(True,):
            return False
        if delivery is not None or billing is not None:
            if delivery!=target or billing not in {None,target}:
                return False
            if billing is None:
                if current_only:
                    return False
                cursor.execute("SELECT hookstride_data.versioned_billing_history(%s)",(workspace,))
                if cursor.fetchone()!=(False,):
                    return False
            cursor.execute(
                "SELECT hookstride_data.versioned_delivery_configuration_fresh(%s,false)",
                (project.pk,),
            )
            if cursor.fetchone()!=(True,):
                return False
        elif current_only:
            return False
        else:
            # Existing legacy handoff may be migrated only by the subsequent
            # exact atomic owner preparation; its already-funded work stays.
            cursor.execute(
                """SELECT EXISTS(SELECT FROM hookstride_data.workspace_intake_grant_projects gp
                   JOIN hookstride_data.workspace_intake_grants g
                     ON g.allocation_id=gp.allocation_id
                   JOIN hookstride_data.projects p ON p.id=gp.project_id
                   WHERE gp.project_id=%s AND g.workspace_id=%s
                     AND p.delivery_authority_allocation_id=g.allocation_id
                     AND p.delivery_authority_grant_epoch=g.allocation_epoch)""",
                (project.pk,workspace),
            )
            if cursor.fetchone()!=(True,):
                return False
    return True


def runtime_preflight(workspace_id,manifest,project_limit,*,target_id=None,project_id=None,
                      plan,transfer_legacy=False,current_only=False):
    if connection.vendor!="postgresql":
        return False
    try:
        workspace=UUID(str(workspace_id))
        expected=UUID(str(target_id)) if target_id is not None else None
        selected=UUID(str(project_id)) if project_id is not None else None
        if (
            not workspace.int or (expected is not None and not expected.int)
            or not isinstance(manifest,str) or len(manifest)!=64
            or any(c not in "0123456789abcdef" for c in manifest)
            or type(project_limit) is not int or not 1<=project_limit<=50
            or plan not in {"free","flex","team","custom"}
        ):
            return False
        with transaction.atomic(),connection.cursor() as cursor:
            target=_physical_target(cursor,manifest,expected)
            if target is None:
                return False
            cursor.execute(
                "SELECT pg_try_advisory_xact_lock(hashtextextended(%s,0))",
                (f"hookstride-go-escrow:{workspace}",),
            )
            if cursor.fetchone()!=(True,):
                return False
            cursor.execute(
                "SELECT id FROM public.webhooks_account WHERE id=%s AND is_active "
                "FOR NO KEY UPDATE NOWAIT",
                (workspace,),
            )
            if cursor.fetchone()!=(workspace,):
                return False
            cursor.execute(
                "SELECT count(*) FROM unnest(%s::text[]) signature "
                "WHERE to_regprocedure(signature) IS NULL",
                (list(_FULL_CONFIGURATION),),
            )
            if cursor.fetchone()!=(0,):
                return False
            if plan in {"flex","team"}:
                cursor.execute(
                    "SELECT hookstride_data.event_plan_effective_project_limit(%s,%s)",
                    (workspace,target),
                )
                active_cap=cursor.fetchone()[0]
                if type(active_cap) is not int or not 0<=active_cap<=50:
                    return False
                project_limit=max(project_limit,active_cap)
            projects=list(Project.objects.select_for_update(nowait=True).filter(
                account_id=workspace,is_active=True,environment=Project.Environment.PRODUCTION,
            ).order_by("pk")[:project_limit+1])
            if (
                not 0<len(projects)<=project_limit
                or (selected is not None and selected not in {p.pk for p in projects})
                or (plan=="free" and len(projects)!=1)
            ):
                return False
            if not operational_evidence(workspace,target,manifest).role_and_source_ready:
                return False
            if not _configuration_available(
                cursor,workspace,target,projects,current_only=current_only,
            ):
                return False
            if transfer_legacy and not _legacy_transfer_exact(cursor,workspace,target):
                return False
            # Recheck actual physical pin after every scope/lease lock.
            return _physical_target(cursor,manifest,target)==target
    except (DatabaseError,GoEscrowConflict,ValueError,TypeError,AttributeError):
        return False
