#!/usr/bin/env python3
"""Safe staging-only, opt-in Hookstride application compatibility probe.

No third-party app or production account is needed. It submits synthetic
events to a destination explicitly identified as a disposable TEST receiver.

Run without --execute to preview scenarios. See docs/RELEASE_READINESS.md.
"""

import argparse
import json
import os
import sys
import time
import uuid
from urllib.error import HTTPError, URLError
from urllib.parse import urlparse
from urllib.request import HTTPRedirectHandler, Request, build_opener

SCENARIOS = {
    "collaboration": ("task.updated", {"task_id": "TEST-104", "status": "done"}),
    "iot": ("sensor.temperature.high", {"device_id": "TEST-SENSOR-7", "celsius": 42.8}),
    "notifications": (
        "notification.requested",
        {"recipient_id": "TEST-USER-8", "channel": "push"},
    ),
    "automation": (
        "document.processed",
        {"job_id": "TEST-JOB-1", "result": "ready"},
    ),
    "logistics": ("vehicle.arrived", {"shipment_id": "TEST-SHIP-9"}),
    "identity": (
        "verification.completed",
        {"session_id": "TEST-SESSION-1", "decision": "review_required"},
    ),
}


class ProbeError(Exception):
    pass


class RejectRedirects(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise ProbeError("Unexpected API redirect; refusing to forward credentials.")


OPENER = build_opener(RejectRedirects())


def request_json(base, path, key, *, data=None, idempotency=None):
    headers = {
        "Authorization": "Bearer " + key,
        "Accept": "application/json",
    }
    if data is not None:
        headers["Content-Type"] = "application/json"
    if idempotency is not None:
        headers["Idempotency-Key"] = idempotency
    req = Request(
        base + path,
        headers=headers,
        method="POST" if data is not None else "GET",
        data=json.dumps(data).encode("utf-8") if data is not None else None,
    )
    try:
        with OPENER.open(req, timeout=15) as response:
            return response.status, json.load(response)
    except HTTPError as exc:
        raise ProbeError(f"{path} returned HTTP {exc.code}") from exc
    except (URLError, TimeoutError, ValueError) as exc:
        raise ProbeError(f"Could not query {path} securely") from exc


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--scenario",
        choices=["all", *SCENARIOS],
        default="all",
        help="Pilot category; 'all' runs six synthetic scenarios.",
    )
    parser.add_argument(
        "--execute",
        action="store_true",
        help="Opt in to sending events to the configured TEST destination.",
    )
    parser.add_argument(
        "--confirm-test-receiver",
        action="store_true",
        help="Confirm the receiver is disposable and no real users are notified.",
    )
    parser.add_argument(
        "--max-wait",
        type=int,
        default=60,
        help="Seconds to poll each event after API acceptance (default 60).",
    )
    args = parser.parse_args()
    categories = list(SCENARIOS) if args.scenario == "all" else [args.scenario]
    for category in categories:
        event_type, payload = SCENARIOS[category]
        print(f"DRY-RUN SCENARIO {category}: {event_type} {json.dumps(payload)}")
    if not args.execute:
        print(
            "No network calls made. Use --execute --confirm-test-receiver for staging."
        )
        return 0

    if not args.confirm_test_receiver:
        parser.error("--execute requires --confirm-test-receiver.")
    if args.max_wait < 0 or args.max_wait > 600:
        parser.error("--max-wait must be between 0 and 600.")
    base = os.getenv("HOOKSTRIDE_API_URL", "").rstrip("/")
    key = os.getenv("HOOKSTRIDE_API_KEY", "")
    endpoint_id = os.getenv("HOOKSTRIDE_TEST_ENDPOINT_ID", "")
    expected_url = os.getenv("HOOKSTRIDE_TEST_ENDPOINT_URL", "")
    if not all((base, key, endpoint_id, expected_url)):
        parser.error(
            "Set HOOKSTRIDE_API_URL, HOOKSTRIDE_API_KEY, "
            "HOOKSTRIDE_TEST_ENDPOINT_ID, HOOKSTRIDE_TEST_ENDPOINT_URL."
        )
    parsed_base = urlparse(base)
    parsed_expected = urlparse(expected_url)
    if parsed_base.scheme != "https" or not parsed_base.netloc:
        parser.error("HOOKSTRIDE_API_URL must be HTTPS.")
    if parsed_expected.scheme != "https" or not parsed_expected.netloc:
        parser.error("HOOKSTRIDE_TEST_ENDPOINT_URL must be HTTPS.")
    try:
        uuid.UUID(endpoint_id)
    except ValueError:
        parser.error("HOOKSTRIDE_TEST_ENDPOINT_ID must be a UUID.")
    if not any(word in expected_url.lower() for word in ("test", "staging", "sandbox")):
        parser.error(
            "A disposable test/sandbox receiver URL is required. "
            "Production application receivers are not suitable."
        )

    _, registered = request_json(base, f"/api/v1/endpoints/{endpoint_id}/", key)
    if registered.get("url") != expected_url:
        raise ProbeError(
            "Registered endpoint URL differs from HOOKSTRIDE_TEST_ENDPOINT_URL."
        )
    if not registered.get("is_active"):
        raise ProbeError("The selected test destination is inactive.")

    run = uuid.uuid4().hex[:12]
    failed = False
    for category in categories:
        event_type, payload = SCENARIOS[category]
        body = {
            "endpoint": endpoint_id,
            "event_type": event_type,
            "payload": {**payload, "pilot_run_id": run},
        }
        idempotency = f"pilot-{run}-{category}"
        status, accepted = request_json(
            base, "/api/v1/events/", key, data=body, idempotency=idempotency
        )
        if status != 201 or not accepted.get("id"):
            raise ProbeError(f"{category}: event was not accepted as a new event.")
        event_id = accepted["id"]
        second_status, duplicate = request_json(
            base, "/api/v1/events/", key, data=body, idempotency=idempotency
        )
        if second_status != 200 or duplicate.get("id") != event_id:
            raise ProbeError(
                f"{category}: idempotent duplicate did not return its event."
            )
        deadline = time.monotonic() + args.max_wait
        state = "pending"
        while True:
            _, event = request_json(base, f"/api/v1/events/{event_id}/", key)
            state = event.get("status", "unknown")
            if state in ("delivered", "failed") or time.monotonic() >= deadline:
                break
            time.sleep(2)
        print(f"RESULT {category}: event_id={event_id} status={state}")
        failed |= state != "delivered"
    print(
        "PASS: accepted, deduplicated, and delivered all synthetic events."
        if not failed
        else "INCOMPLETE: at least one event failed or did not finish in the polling window."
    )
    return 1 if failed else 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except ProbeError as exc:
        print(f"PROBE ERROR: {exc}", file=sys.stderr)
        sys.exit(1)
