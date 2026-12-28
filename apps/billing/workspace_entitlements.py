"""Shared workspace allowances backed by the original prepaid purchase records."""

from dataclasses import dataclass

from django.conf import settings
from django.db.models import Min, Q
from django.utils import timezone
from rest_framework.exceptions import APIException, PermissionDenied

from apps.controlplane.models import ProjectSubscription
from apps.webhooks.models import Account, Project

from .plan_policy import FEATURE_PLANS, POLICY_VERSION, active_project_limits


class WorkspacePlanUnavailable(APIException):
    status_code=503
    default_code="WORKSPACE_PLAN_UNAVAILABLE"
    default_detail="The verified workspace plan is temporarily unavailable."

    def __init__(self):
        super().__init__({
            "detail":self.default_detail,"code":self.default_code,
        })


@dataclass(frozen=True)
class WorkspaceEntitlement:
    plan: str
    monthly_limit: int | None
    flex: tuple[ProjectSubscription, ...] = ()
    has_paid_plan: bool = False
    flex_suspended: bool = False
    team: tuple[ProjectSubscription, ...] = ()


def lock_workspace(account_id, *, require_active=False):
    # Keep FK inserts compatible with this lock. Intake and billing mutations
    # take the workspace lock before individual subscriptions and usage rows.
    workspaces = Account.objects.select_for_update(no_key=True)
    if not require_active:
        workspaces.only("pk").get(pk=account_id)
        return
    # Check the row after locking it, never the account cached by request auth.
    workspace = workspaces.only("pk", "is_active").get(pk=account_id)
    if not workspace.is_active:
        raise PermissionDenied({
            "detail": "This workspace is inactive.",
            "code": "WORKSPACE_INACTIVE",
        })


def active_paid_subscriptions(account_id, *, now=None):
    now = now or timezone.now()
    return (
        ProjectSubscription.objects.filter(
            project__account_id=account_id,
            project__environment=Project.Environment.PRODUCTION,
            provider__in=[ProjectSubscription.Provider.DIRECT, ProjectSubscription.Provider.MANUAL],
            status=ProjectSubscription.Status.ACTIVE,
            plan_code__in=["team", "flex"],
        )
        .filter(
            Q(plan_code="flex") | Q(current_period_end__isnull=True) | Q(current_period_end__gt=now)
        )
        .select_related("project")
        .order_by("pk")
    )


def workspace_entitlement(project, *, subscriptions=None):
    paid = tuple(
        active_paid_subscriptions(project.account_id) if subscriptions is None else subscriptions
    )
    team = tuple(row for row in paid if row.plan_code == "team")
    flex = tuple(row for row in paid if row.plan_code == "flex")
    if team:
        allowances = [row.project.monthly_event_quota for row in team]
        quota = sum(allowances) if all(value is not None for value in allowances) else None
        return WorkspaceEntitlement("team", quota, flex, has_paid_plan=True, team=team)
    if flex:
        return WorkspaceEntitlement("flex", None, flex, has_paid_plan=True)

    if ProjectSubscription.objects.filter(
        project__account_id=project.account_id, plan_code="flex",
        project__environment=Project.Environment.PRODUCTION,
        provider=ProjectSubscription.Provider.DIRECT,
    ).exists():
        return WorkspaceEntitlement("free", 0, flex_suspended=True)

    # Historic operator-provisioned projects can carry a custom lower limit.
    limit = Project.objects.filter(
        account_id=project.account_id, is_active=True,
        environment=Project.Environment.PRODUCTION,
    ).aggregate(limit=Min("monthly_event_quota"))["limit"]
    if limit is None or limit > settings.CONTROL_DEFAULT_EVENT_QUOTA:
        limit = settings.CONTROL_DEFAULT_EVENT_QUOTA
    return WorkspaceEntitlement("free", limit)


def flex_credits(subscription):
    return max(0, int((subscription.metadata or {}).get("flex_credits", 0)))


def require_team_invitations(account_id):
    if not can_invite(account_id):
        raise PermissionDenied({
            "detail": "Workspace invitations require Team or Flex.",
            "code": "PAID_WORKSPACE_REQUIRED",
        })

def can_invite(account_id):
    versioned=verified_versioned_resource_plan(account_id)
    if versioned is not None:
        if versioned[0]=="unavailable":
            raise WorkspacePlanUnavailable()
        return versioned[0] in {"flex","team","custom"}
    return active_paid_subscriptions(account_id).exists()


@dataclass(frozen=True)
class WorkspaceProjectAllowance:
    plan: str
    active: int
    limit: int | None
    available: bool = True

    @property
    def remaining(self):
        if not self.available or self.limit is None:
            return None
        return max(0,self.limit-self.active)

    @property
    def can_create(self):
        return self.available and (self.limit is None or self.active < self.limit)

    def as_dict(self):
        if not self.available:
            return {
                "plan":None,"active_projects":self.active,"active_project_limit":None,
                "remaining_project_slots":None,"available":False,
                "code":"WORKSPACE_PLAN_UNAVAILABLE",
            }
        return {
            "plan": self.plan,
            "active_projects": self.active,
            "active_project_limit": self.limit,
            "remaining_project_slots": self.remaining,
        }


def verified_versioned_resource_plan(account_id):
    """Resolve commissioned purchase identity, never reopen legacy quota."""
    from .custom_runtime import custom_workspace_resource_plan
    from .event_plan_runtime import versioned_workspace_resource_plan

    custom=custom_workspace_resource_plan(account_id)
    versioned=versioned_workspace_resource_plan(account_id)
    if custom is not None:
        if custom[0]=="unavailable":
            return ("unavailable",None)
        if custom[0]!="custom" or type(custom[1]) is not int or not 10<=custom[1]<=50:
            return ("unavailable",None)
        # The exact Custom verifier checks reciprocal sealed old authority.
        # A concurrently active EventPlan is never overridden.
        if versioned is not None and versioned[0]!="unavailable":
            return ("unavailable",None)
        return custom
    if versioned is None:
        from .models import CustomWorkspacePeriod

        # Exact settled Custom history permits a NEW verified Free or paid
        # authority, not automatic revival of the schema-1 Free allowance.
        if CustomWorkspacePeriod.objects.filter(
            workspace_id=account_id,starts_at__isnull=False,
        ).exists():
            return ("unavailable",None)
    return versioned


def effective_resource_plan(account_id):
    """Resolve workspace capacity plan without multiplying slots by purchases."""
    versioned=verified_versioned_resource_plan(account_id)
    if versioned is not None:
        if versioned[0]=="unavailable":
            raise WorkspacePlanUnavailable()
        return versioned[0]
    plans = set(active_paid_subscriptions(account_id).values_list("plan_code", flat=True))
    if "team" in plans:
        return "team"
    if "flex" in plans:
        return "flex"
    return "free"


def commercial_plan(account_id):
    """Exact activated paid plan; written agreements remain distinct."""
    from apps.billing.enterprise_contracts import active_enterprise_contract

    versioned = verified_versioned_resource_plan(account_id)
    if versioned is not None:
        if versioned[0] == "unavailable":
            raise WorkspacePlanUnavailable()
        return versioned[0]
    contract = active_enterprise_contract(account_id)
    if contract:
        from .models import CustomWorkspacePeriod

        if contract.reference.startswith("self-service-custom:") or (
            CustomWorkspacePeriod.objects.filter(
                workspace_id=account_id,contract_id=contract.pk,
            ).exists()
        ):
            raise WorkspacePlanUnavailable()
        return "custom"
    return effective_resource_plan(account_id)


def feature_tier(account_id):
    """Custom includes Team features. Funding and resource slots remain separate."""
    plan = commercial_plan(account_id)
    return "team" if plan == "custom" else plan


def plan_feature_available(account_id, feature):
    versioned=verified_versioned_resource_plan(account_id)
    if versioned is not None:
        if versioned[0]=="unavailable":
            raise WorkspacePlanUnavailable()
        # A commissioned purchased plan needs no workspace/deployment enable
        # switch to receive its product features.
        return versioned[0] in FEATURE_PLANS[feature]
    plan=feature_tier(account_id)
    return not settings.HOOKSTRIDE_COMMERCIAL_ENTITLEMENTS_ENABLED or plan in FEATURE_PLANS[feature]


def history_days(account_id, plan=None):
    from apps.billing.enterprise_contracts import active_enterprise_contract

    versioned = verified_versioned_resource_plan(account_id)
    if versioned is not None:
        if versioned[0] == "unavailable":
            raise WorkspacePlanUnavailable()
        if versioned[0] == "custom":
            from .custom_runtime import custom_workspace_active_terms

            terms = custom_workspace_active_terms(account_id)
            if terms is None or type(terms.get("retention_days")) is not int:
                raise WorkspacePlanUnavailable()
            days = terms["retention_days"]
            if not 7 <= days <= 360:
                raise WorkspacePlanUnavailable()
            return days
        return {"free": 7, "flex": 30, "team": 90}[versioned[0]]
    contract = active_enterprise_contract(account_id)
    if contract and contract.retention_days:
        if contract.reference.startswith("self-service-custom:"):
            raise WorkspacePlanUnavailable()
        return contract.retention_days
    if plan is None or plan == "custom":
        plan = effective_resource_plan(account_id)
    return standard_history_days()[plan]


def standard_history_days():
    return {
        "free": settings.WEBHOOK_FREE_LOG_RETENTION_DAYS,
        "flex": settings.WEBHOOK_EVENT_RETENTION_DAYS,
        "team": settings.WEBHOOK_TEAM_LOG_RETENTION_DAYS,
    }


def workspace_plan_features(account_id):
    versioned=verified_versioned_resource_plan(account_id)
    if versioned is not None:
        if versioned[0]=="unavailable":
            return {"version":POLICY_VERSION,"plan":None,"included":None,
                    "available":False,"retention_days":None,"code":"WORKSPACE_PLAN_UNAVAILABLE"}
        plan=versioned[0]
    else:
        plan=commercial_plan(account_id)
        if not settings.HOOKSTRIDE_COMMERCIAL_ENTITLEMENTS_ENABLED:
            return None
    return {
        "version": POLICY_VERSION,
        "plan": plan,
        "retention_days": history_days(account_id, plan),
        "included": {feature: plan in plans for feature, plans in FEATURE_PLANS.items()},
    }


def require_plan_feature(project, feature):
    if not plan_feature_available(project.account_id, feature):
        raise PermissionDenied({
            "detail": "This feature is unavailable on the current workspace plan.",
            "code": "PLAN_FEATURE_REQUIRED",
            "feature": feature,
        })


def workspace_project_allowance(account_id, *, environment=Project.Environment.PRODUCTION):
    """Read-only advisory snapshot; enforce creation only under workspace lock.

    Team takes precedence over Flex, as in the event entitlement. Multiple
    purchases do not multiply infrastructure resource slots.
    """
    versioned=verified_versioned_resource_plan(account_id)
    if versioned is not None:
        if environment not in Project.Environment.values:
            raise ValueError("Unknown project environment.")
        active=Project.objects.filter(
            account_id=account_id,is_active=True,environment=environment,
        ).count()
        return WorkspaceProjectAllowance(
            versioned[0],active,versioned[1],available=versioned[0]!="unavailable",
        )
    subscriptions = tuple(active_paid_subscriptions(account_id))
    plans = {row.plan_code for row in subscriptions}
    limits = active_project_limits()
    if "team" in plans:
        plan, limit = "team", limits["team"]
    elif "flex" in plans:
        plan, limit = "flex", limits["flex"]
        # An exhausted Flex purchase does not admit additional projects. Keep
        # the advisory allowance and the transactional creation gate identical.
        if not any(flex_credits(row) > 0 for row in subscriptions if row.plan_code == "flex"):
            limit = 1
    else:
        plan, limit = "free", 1
    if environment not in Project.Environment.values:
        raise ValueError("Unknown project environment.")
    active = Project.objects.filter(
        account_id=account_id, is_active=True, environment=environment,
    ).count()
    return WorkspaceProjectAllowance(plan, active, limit)


def can_add_project(account_id):
    return workspace_project_allowance(account_id).can_create

