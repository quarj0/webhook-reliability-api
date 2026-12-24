"""Commercial mTLS eligibility, distinct from project TLS configuration."""

from apps.billing.enterprise_contracts import contract_for_enterprise_feature
from apps.webhooks.models import Project


def mtls_contract(project, *, now=None):
    if not project.is_active or project.environment != Project.Environment.PRODUCTION:
        return None
    return contract_for_enterprise_feature(project.account_id, "mtls", now=now)
