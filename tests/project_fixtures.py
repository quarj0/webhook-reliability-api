from apps.controlplane.models import AccountMembership
from apps.projects.creation import create_project


def create_test_project(owner):
    membership = AccountMembership.objects.get(user=owner, role=AccountMembership.Role.OWNER)
    return create_project(account_id=membership.account_id, name="Production", slug="production")
