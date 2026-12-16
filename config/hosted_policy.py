"""Product capabilities belong to the application, not Compose feature flags."""

HOSTED_CONTROL = "hosted-control"
HOSTED_PUBLISHER = "hosted-publisher"

COMMON = frozenset({
    "HOOKSTRIDE_COMMERCIAL_ENTITLEMENTS_ENABLED",
    "WEBHOOK_INGRESS_ENABLED",
    "WEBHOOK_GO_ADVANCED_ROUTE_CONDITIONS_ENABLED",
    "HOOKSTRIDE_GO_PAYLOAD_CONTRACTS_ENABLED",
})
CONTROL = COMMON | {
    "HOOKSTRIDE_ACCOUNT_ERASURE_ENABLED",
    "HOOKSTRIDE_GO_RECOVERY_ALERTS_ENABLED",
    "HOOKSTRIDE_GO_TERMINAL_ALERTS_ENABLED",
}


def mandatory_feature(role: str, name: str) -> bool:
    """Use runtime identity, never a per-feature deployment toggle."""
    if role == HOSTED_CONTROL:
        return name in CONTROL
    if role == HOSTED_PUBLISHER:
        return name in COMMON
    return False
