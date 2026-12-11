#!/usr/bin/env python3
"""Opt-in synthetic delivery: isolated test API key -> owned signed receiver.

The caller must explicitly assert this is a test project and a disposable
test-only receiver. Never run against customer data or production destinations.
"""

import argparse
import json
import os
import sys
import time
import uuid
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener

from monitor import secure_origin

EVENT_TYPE = "hookstride.synthetic.delivery"


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def send_and_verify(
    api_origin,
    receiver_origin,
    destination_id,
    api_key,
    read_token,
    *,
    poll_seconds=45,
    opener=None,
    sleep=time.sleep,
):
    """Never include tokens or provider HTTP responses in errors/return values."""
    opener = opener or build_opener(NoRedirect())
    probe_id = uuid.uuid4().hex
    destination_id = str(uuid.UUID(destination_id))
    body = json.dumps(
        {
            "endpoint": destination_id,
            "event_type": EVENT_TYPE,
            "payload": {"probe_id": probe_id, "synthetic": True},
        },
        separators=(",", ":"),
    ).encode()
    req = Request(
        api_origin + "/api/v1/events/",
        data=body,
        headers={
            "Authorization": "Bearer " + api_key,
            "Content-Type": "application/json",
            "Idempotency-Key": "synthetic-" + probe_id,
            "User-Agent": "Hookstride-Synthetic-Probe/1",
        },
        method="POST",
    )
    acceptance_confirmed = False
    event_id = None
    acceptance_elapsed_ms = None

    def outcome(result, stage, **extra):
        return {
            "result": result,
            "stage": stage,
            "acceptance_confirmed": acceptance_confirmed,
            "acceptance_elapsed_ms": acceptance_elapsed_ms,
            "probe_id": probe_id,
            "event_id": event_id,
            **extra,
        }

    acceptance_started = time.monotonic()
    try:
        with opener.open(req, timeout=10) as response:
            if response.status not in (200, 201):
                return outcome("failed", "acceptance")
            item = json.loads(response.read(4096))
            event_id = str(uuid.UUID(item["id"]))
            acceptance_confirmed = True
            acceptance_elapsed_ms = round((time.monotonic() - acceptance_started) * 1000, 2)
    except HTTPError as exc:
        error_body = exc.read(2048).decode("utf-8", errors="replace").lower()
        reason = next(
            (
                label
                for text, label in (
                    ("average request size too large", "proxy_average_request_limit"),
                    ("request size too large", "proxy_request_limit"),
                    ("upstream request timeout", "upstream_timeout"),
                    ("upstream connect error", "upstream_connection"),
                    ("upstream overflow", "upstream_overflow"),
                )
                if text in error_body
            ),
            "unclassified_http_error",
        )
        return outcome("failed", "acceptance", http_status=exc.code, http_error_reason=reason)
    except URLError, OSError, ValueError, KeyError, TypeError:
        # A lost acceptance response does not prove the event was rejected.
        # The private receiver can independently confirm this random probe.
        pass

    deadline = time.monotonic() + poll_seconds
    while time.monotonic() < deadline:
        req = Request(
            receiver_origin + "/receipts/" + probe_id,
            headers={
                "Authorization": "Bearer " + read_token,
                "User-Agent": "Hookstride-Synthetic-Probe/1",
            },
        )
        try:
            with opener.open(req, timeout=5) as response:
                if response.status == 200:
                    payload = json.loads(response.read(2048))
                    received_id = str(uuid.UUID(payload.get("event_id", "")))
                    if payload.get("received") is True and (
                        received_id == event_id
                        or (not acceptance_confirmed and payload.get("verified") is True)
                    ):
                        return outcome("delivered", "receiver", event_id=received_id)
                    return outcome("failed", "receipt_mismatch")
        except HTTPError as exc:
            if exc.code != 404:
                return outcome("failed", "receiver_lookup")
        except URLError, OSError, ValueError, TypeError:
            return outcome("unknown", "receiver_lookup")
        sleep(min(2, max(0, deadline - time.monotonic())))
    # A 45s timeout does not necessarily mean terminal failure: normal retries
    # can later succeed. Record an unknown result, never a fabricated failure.
    return outcome(
        "unknown", "pending_delivery" if acceptance_confirmed else "ambiguous_acceptance"
    )


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--api-origin", required=True)
    p.add_argument("--receiver-origin", required=True)
    p.add_argument("--destination", required=True)
    p.add_argument("--execute", action="store_true")
    p.add_argument("--confirm-test-project", action="store_true")
    p.add_argument("--poll-seconds", type=int, default=45)
    args = p.parse_args(argv)
    if not args.execute:
        print(
            "Dry run: no event submitted. "
            "Use --execute --confirm-test-project for isolated staging."
        )
        return 0
    if not args.confirm_test_project:
        p.error("Must explicitly confirm the project and receiver are test-only.")
    api_key = os.getenv("HOOKSTRIDE_TEST_API_KEY", "")
    receipt_key = os.getenv("HOOKSTRIDE_TEST_RECEIPT_TOKEN", "")
    if not api_key.startswith("whrk_") or len(receipt_key) < 32:
        p.error("Set isolated HOOKSTRIDE_TEST_API_KEY and HOOKSTRIDE_TEST_RECEIPT_TOKEN.")
    if args.poll_seconds < 1 or args.poll_seconds > 120:
        p.error("--poll-seconds must be between 1 and 120")
    result = send_and_verify(
        secure_origin(args.api_origin),
        secure_origin(args.receiver_origin),
        args.destination,
        api_key,
        receipt_key,
        poll_seconds=args.poll_seconds,
    )
    print(json.dumps(result, sort_keys=True))
    return 0 if result["result"] == "delivered" else 1


if __name__ == "__main__":
    sys.exit(main())
