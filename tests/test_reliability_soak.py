import importlib.util
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1] / "ops" / "reliability"
sys.path.insert(0, str(ROOT))
spec = importlib.util.spec_from_file_location("reliability_soak", ROOT / "soak_test.py")
soak = importlib.util.module_from_spec(spec)
spec.loader.exec_module(soak)
sys.path.remove(str(ROOT))


def test_soak_refuses_production_unbounded_duration_rate_or_budget():
    for api, minutes, rate, budget in (
        ("https://api.hookstride.com", 30, 0.5, 1000),
        ("https://api-dev.hookstride.com", 61, 0.5, 5000),
        ("https://api-dev.hookstride.com", 30, 2, 5000),
        ("https://api-dev.hookstride.com", 30, float("nan"), 1000),
        ("https://api-dev.hookstride.com", 30, 1, 1000),
    ):
        with pytest.raises(ValueError):
            soak.plan(api, "https://owned-receiver.example", minutes, rate, budget)
    assert (
        soak.plan(
            "https://api-dev.hookstride.com", "https://owned-receiver.example", 30, 0.5, 1000
        )[2]
        == 900
    )


def test_soak_paces_batches_persists_progress_and_stops_on_ambiguous_admission(tmp_path):
    now = [0]
    calls = []

    def execute(*args, **kwargs):
        calls.append(now[0])
        return {
            "total": kwargs["total"],
            "accepted": kwargs["total"],
            "delivered_confirmed": kwargs["total"],
            "failed": 0,
            "unknown_or_pending": 0,
            "receipts_recovering_lost_acceptance": 0,
            "acceptance_error_reasons": {},
            "admission_request_failures": 0,
            "ambiguous_acceptance": 0,
            "acceptance_http_failures": {},
        }

    output = tmp_path / "soak.json"
    result = soak.run(
        "api",
        "receiver",
        "id",
        "secret",
        "token",
        20,
        1,
        output,
        None,
        clock=lambda: now[0],
        sleeper=lambda delay: now.__setitem__(0, now[0] + delay),
        execute=execute,
    )
    assert calls == [0, 10]
    assert result["completed"] and result["elapsed_seconds"] == 20
    assert json.loads(output.read_text())["confirmed"] == 20
    assert "secret" not in output.read_text()
    calls.clear()

    def ambiguous(*args, **kwargs):
        data = execute(*args, **kwargs)
        data["receipts_recovering_lost_acceptance"] = 1
        return data

    result = soak.run(
        "api",
        "receiver",
        "id",
        "secret",
        "token",
        20,
        1,
        output,
        None,
        clock=lambda: now[0],
        execute=ambiguous,
    )
    assert len(calls) == 1
    assert not result["completed"] and "stop_reason" in result
