#!/usr/bin/env python3
"""Explicit isolated-staging ramp; separate from the conservative pilot tool.

Never creates paid allowance or changes server throttles. Stops on the first
failed/pending stage, and identifies HTTP rejection separately from delivery.
"""

import argparse
import json
import math
import os
import sys
import uuid
from datetime import UTC, datetime
from pathlib import Path
from urllib.request import Request, build_opener

import load_test
from pooled_transport import PooledOpener
from synthetic import NoRedirect


def plan(api, receiver, rates, seconds, budget):
    api, receiver = load_test.validate_target(api, receiver, 1, 1, 1)
    if not 10 <= seconds <= 300 or not 1 <= budget <= 5000:
        raise ValueError("Capacity duration must be 10-300 seconds and budget 1-5000 events.")
    if (
        not rates
        or len(rates) > 5
        or any(not math.isfinite(rate) or not 0.1 <= rate <= 50 for rate in rates)
    ):
        raise ValueError("Use 1-5 rates, each between 0.1 and 50 events/sec.")
    if rates != sorted(set(rates)):
        raise ValueError("Stage rates must increase without duplicates.")
    stages = [
        {
            "rate": rate,
            "total": math.ceil(rate * seconds),
            "concurrency": min(100, max(2, math.ceil(rate * 3))),
        }
        for rate in rates
    ]
    if sum(stage["total"] for stage in stages) > budget:
        raise ValueError("The proposed stages exceed the explicit event budget.")
    return api, receiver, stages


def preflight(api, key, expected_project, planned_events, *, opener=None):
    expected_project = str(uuid.UUID(expected_project))
    opener = opener or build_opener(NoRedirect())

    def get(route):
        request = Request(
            api + "/api/v1/" + route,
            headers={
                "Authorization": "Bearer " + key,
                "User-Agent": "Hookstride-Capacity-Probe/1",
            },
        )
        with opener.open(request, timeout=10) as response:
            if response.status != 200:
                raise ValueError("Staging preflight failed.")
            return json.loads(response.read(8192))

    project = get("project/")
    if str(project.get("id")) != expected_project or not project.get("is_active"):
        raise ValueError("API key is not for the expected active staging project.")
    usage = get("usage/")
    remaining = usage.get("events_remaining")
    if remaining is not None and remaining < planned_events:
        raise ValueError("Insufficient existing staging event allowance for this ramp.")


def run(api, receiver, destination, key, token, stages, *, opener=None):
    outcomes = []
    for stage in stages:
        result = load_test.execute(
            api,
            receiver,
            destination,
            key,
            token,
            total=stage["total"],
            concurrency=stage["concurrency"],
            rate=stage["rate"],
            poll_seconds=90,
            opener=opener,
        )
        outcomes.append(result)
        if not load_test.strict_stage_passed(result, stage["total"]):
            break
    return {
        "schema_version": 1,
        "generated_at": datetime.now(UTC).isoformat(),
        "environment": "isolated-staging",
        "stages": outcomes,
        "completed_all_stages": len(outcomes) == len(stages)
        and all(load_test.strict_stage_passed(item, stage["total"])
                for item, stage in zip(outcomes, stages, strict=True)),
        "limits": "At most 5000 synthetic events, 50 offered events/sec and 100 client threads.",
        "interpretation": "Observed confirmation includes receipt polling and retry drain. "
        "HTTP 429 is an admission/throttle result, not proof of worker saturation. "
        "This finite run does not establish an SLA or capacity beyond its duration and workload.",
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--api-origin", required=True)
    parser.add_argument("--receiver-origin", required=True)
    parser.add_argument("--destination", required=True)
    parser.add_argument("--project", required=True)
    parser.add_argument("--rates", default="1,5,20,50")
    parser.add_argument("--seconds", type=int, default=60)
    parser.add_argument("--event-budget", type=int, default=5000)
    parser.add_argument("--execute", action="store_true")
    parser.add_argument("--confirm-isolated-capacity", action="store_true")
    parser.add_argument("--output")
    args = parser.parse_args(argv)
    try:
        rates = [float(value) for value in args.rates.split(",")]
        api, receiver, stages = plan(
            args.api_origin, args.receiver_origin, rates, args.seconds, args.event_budget
        )
        uuid.UUID(args.project)
        uuid.UUID(args.destination)
    except ValueError as exc:
        parser.error(str(exc))
    if not args.execute:
        print(
            json.dumps(
                {
                    "dry_run": True,
                    "stages": stages,
                    "planned_events": sum(item["total"] for item in stages),
                }
            )
        )
        return 0
    if not args.confirm_isolated_capacity:
        parser.error("Confirm isolated staging with --confirm-isolated-capacity.")
    key = os.environ.get("HOOKSTRIDE_TEST_API_KEY", "")
    token = os.environ.get("HOOKSTRIDE_TEST_RECEIPT_TOKEN", "")
    if not key.startswith("whrk_") or len(token) < 32:
        parser.error("Separate staging API key and receipt token are required.")
    with PooledOpener() as opener:
        try:
            preflight(api, key, args.project, sum(item["total"] for item in stages), opener=opener)
        except Exception as exc:
            # Exception values from HTTP libraries may contain sensitive data.
            print(json.dumps({"result": "preflight_failed", "error_class": type(exc).__name__}))
            return 1
        output = run(api, receiver, args.destination, key, token, stages, opener=opener)
    report = json.dumps(output, indent=2, sort_keys=True)
    if args.output:
        Path(args.output).write_text(report + "\n", encoding="utf-8")
    print(report)
    return 0 if output["completed_all_stages"] else 1


if __name__ == "__main__":
    sys.exit(main())
