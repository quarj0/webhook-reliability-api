"""Support should retrieve reviewed live-service and comparison guidance."""
from apps.support.ai import SYSTEM_PROMPT
from apps.support.knowledge import retrieve


def test_live_service_answer_uses_verified_status_guidance():
    matches = retrieve("Is Hookstride live?")
    live = next((item for item in matches if item["title"] == "Live status and incoming availability"), None)
    assert live is not None
    assert live["url"] == "/status"
    assert "asynchronous" in live["excerpt"]
    assert "real-time delivery" in live["excerpt"]


def test_gateway_comparison_has_balanced_retrievable_content():
    matches = retrieve("How is Hookstride different from a full webhook gateway?")
    comparison = next(
        (item for item in matches if item["title"] == "How Hookstride compares with full webhook gateways"),
        None,
    )
    assert comparison is not None
    assert comparison["url"] == "/how-it-works"
    assert "competing products" in comparison["excerpt"]
    assert "arbitrary transformation scripts" in comparison["excerpt"]


def test_support_prompt_rejects_unsupported_gateway_and_realtime_claims():
    assert "Do not imply competitors lack basic webhook capabilities" in SYSTEM_PROMPT
    assert "do not claim" in SYSTEM_PROMPT
    assert "real-time webhook delivery" in SYSTEM_PROMPT
