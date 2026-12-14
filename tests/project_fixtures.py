from apps.controlplane.models import AccountMembership
from apps.projects.creation import create_project
from apps.webhooks.models import Project


def create_test_project(owner):
    membership = AccountMembership.objects.get(user=owner, role=AccountMembership.Role.OWNER)
    # Production signup provisions the starter project; development signup may not.
    try:
        return Project.objects.get(account_id=membership.account_id, is_active=True)
    except Project.DoesNotExist:
        return create_project(
            account_id=membership.account_id, name="Production", slug="production",
        )


def grant_test_team(account, project=None):
    from apps.controlplane.models import ProjectSubscription

    if project is None:
        project = Project.objects.create(
            account=account, name="Team billing", slug="team-billing",
        )
    project.monthly_event_quota = 100_000
    project.save(update_fields=["monthly_event_quota"])
    ProjectSubscription.objects.update_or_create(
        project=project, defaults={"provider": "direct", "plan_code": "team", "status": "active"},
    )
