"""Commercial eligibility is canonical and exact; old staging grants are inert."""
from apps.billing.enterprise_contracts import contract_for_enterprise_feature


def saml_contract(config, *, now=None):
    if not config or not config.enterprise_contract_id:
        return None
    contract = contract_for_enterprise_feature(config.account_id, "saml_sso", now=now)
    return contract if contract and contract.pk == config.enterprise_contract_id else None
