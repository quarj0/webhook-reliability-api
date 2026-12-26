"""No-network exact payment-status read verifier regressions."""

import json

import fresh_legacy_paystack_inventory as inventory
import httpx
import pytest


def row(number, status="pending", provider="direct"):
    return ("whr_" + f"{number:032x}", provider, 500, "GHS", status, None)


def verify_doc(item, status, domain="test", provider_id=123):
    return {
        "status": True,
        "data": {
            "id": provider_id,
            "domain": domain,
            "status": status,
            "reference": item[0],
            "amount": item[2],
            "currency": item[3],
            "customer": {"email": "private@example.invalid"},
            "authorization": {"authorization_code": "PRIVATE_AUTH"},
        },
    }


def run(rows, handler, mode="test"):
    calls = []

    def guard(request):
        assert request.method == "GET" and request.url.host == "api.paystack.co"
        assert request.url.scheme == "https"
        calls.append(request)
        return handler(request)

    with httpx.Client(transport=httpx.MockTransport(guard), trust_env=False) as client:
        report = inventory.summarize(rows, (2, 1, 0), mode, client)
    encoded = json.dumps(report)
    assert all(item[0] not in encoded for item in rows)
    assert "private@example" not in encoded and "PRIVATE_AUTH" not in encoded
    assert report["authorizes_cutover"] is False
    assert report["provider_mutation_performed"] is False
    return report, calls


def test_exact_scoped_verify_and_refunds():
    rows = [row(1, "succeeded"), row(2), row(3, "failed"), row(4, provider="rapidapi")]

    def fake(request):
        if request.url.path == "/refund":
            assert request.url.params["transaction"] == "123"
            assert request.url.params["page"] == "1"
            return httpx.Response(
                200,
                json={
                    "status": True,
                    "data": [
                        {
                            "id": 99,
                            "transaction": 123,
                            "domain": "test",
                            "currency": "GHS",
                            "amount": 100,
                            "status": "processed",
                        },
                    ],
                },
            )
        item = next(i for i in rows if request.url.path.endswith(i[0]))
        status = {"succeeded": "success", "pending": "pending", "failed": "abandoned"}[item[4]]
        return httpx.Response(
            200, json=verify_doc(item, status, provider_id=122 + rows.index(item) + 1)
        )

    report, calls = run(rows, fake)
    assert report["outcomes"] == {
        "verified_transactions": 3,
        "successful_test": 1,
        "possible_late_settlement": 1,
        "other_provider_not_sent_to_paystack": 1,
    }
    assert report["verified_processed_refund_amount_minor_by_currency"] == {"GHS": 100}
    assert len(calls) == 4


@pytest.mark.parametrize(
    "change", ["wrong-ref", "wrong-domain", "wrong-amount", "wrong-currency", "bad-id"]
)
def test_wrong_charge_details_never_accepted(change):
    item = row(1)
    doc = verify_doc(item, "success")
    key, value = {
        "wrong-ref": ("reference", row(2)[0]),
        "wrong-domain": ("domain", "live"),
        "wrong-amount": ("amount", 501),
        "wrong-currency": ("currency", "USD"),
        "bad-id": ("id", True),
    }[change]
    doc["data"][key] = value
    report, calls = run([item], lambda _: httpx.Response(200, json=doc))
    assert report["outcomes"]["provider_charge_details_mismatch_or_unrecognized"] == 1
    assert "verified_transactions" not in report["outcomes"] and len(calls) == 1


@pytest.mark.parametrize("code", [401, 403, 429, 404, 400, 302, 500])
def test_unavailable_never_false_terminal_or_redirect(code):
    report, calls = run([row(1), row(2)], lambda _: httpx.Response(code))
    assert len(calls) == (2 if code in (400, 404) else 1)
    assert "verified_transactions" not in report["outcomes"]
    if code in (400, 404):
        assert report["outcomes"]["not_verified_in_configured_domain"] == 2
    else:
        assert report["outcomes"]["not_attempted_after_provider_refusal"] == 1


def test_refund_requires_exact_transaction_and_domain():
    item = row(1, "succeeded")

    def fake(request):
        if request.url.path == "/refund":
            return httpx.Response(
                200,
                json={
                    "status": True,
                    "data": [
                        {
                            "id": 100,
                            "transaction": 456,
                            "domain": "test",
                            "currency": "GHS",
                            "amount": 500,
                            "status": "processed",
                        },
                    ],
                },
            )
        return httpx.Response(200, json=verify_doc(item, "success"))

    report, calls = run([item], fake)
    assert report["outcomes"]["refund_lookup_not_verified"] == 1
    assert not report["verified_processed_refund_amount_minor_by_currency"]
    assert len(calls) == 2


def test_modes_and_live_success_are_distinct():
    assert inventory.key_mode("sk_test_synthetic-key") == "test"
    assert inventory.key_mode("sk_live_synthetic-key") == "live"
    with pytest.raises(inventory.Refused):
        inventory.key_mode("pk_live_synthetic-key")
    item = row(1, "pending")

    def fake(request):
        if request.url.path == "/refund":
            return httpx.Response(200, json={"status": True, "data": []})
        return httpx.Response(200, json=verify_doc(item, "success", domain="live"))

    report, _ = run([item], fake, mode="live")
    assert report["outcomes"]["successful_live"] == 1
    assert report["outcomes"]["successful_but_local_not_settled"] == 1


def test_duplicate_provider_transaction_id_across_distinct_refs_refuses_report():
    rows = [row(1), row(2)]

    def fake(request):
        if request.url.path == "/refund":
            return httpx.Response(200, json={"status": True, "data": []})
        item = next(i for i in rows if request.url.path.endswith(i[0]))
        return httpx.Response(200, json=verify_doc(item, "success", provider_id=123))

    with pytest.raises(inventory.DuplicateProviderIdentity):
        run(rows, fake)
